#!/usr/bin/env python3
"""
Merge all 6 JSON data files from data/ into a single offline-friendly JS bundle:
data/pdf_app_data.js.

Inputs:
  - data/legend_dict.json   -> var PDF_LEGEND = ...;
  - data/toc.json           -> var PDF_TOC = ...;
  - data/hitboxes.json      -> var PDF_HITBOXES = ...;
  - data/tracks.json        -> var PDF_TRACKS = ...;   (default {})
  - data/wires.json         -> var PDF_WIRES = ...;    (default {})
  - data/review_status.json -> var PDF_REVIEW = ...;   (default {})

Usage:
    python tools/build_bundle.py
    python tools/build_bundle.py --data-dir data --out data/pdf_app_data.js
    python tools/build_bundle.py --pretty
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = ROOT_DIR / "data"
DEFAULT_OUT_FILE = DEFAULT_DATA_DIR / "pdf_app_data.js"


def load_json(
    path: Path,
    default: Any,
    strict: bool = False,
    optional: bool = False,
) -> tuple[Any, bool]:
    """Load a JSON file, returning (data, existed)."""
    if not path.exists():
        if strict and not optional:
            raise FileNotFoundError(f"Missing required input file: {path}")
        if not optional:
            print(f"[WARN] Missing input file: {path}", file=sys.stderr)
        return default, False

    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f), True
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {path}: {exc}") from exc


def normalize_legend(raw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "components": {},
        "grounds": {},
        "plus_nodes": {},
        "terminals": {},
        "fuses_ce1": {},
        "fuses_ce2": {},
        "relays_ref": {},
        "fusebox_connectors_ce1": {},
        "fusebox_connectors_ce2": {},
        "graphic_symbols": [],
    }
    if not isinstance(raw, dict):
        return base
    merged = dict(base)
    for k, v in raw.items():
        merged[k] = v
    return merged


def normalize_toc(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        for key in ("pages", "toc", "items"):
            if isinstance(raw.get(key), list):
                return raw[key]
    return []


def normalize_page_map(raw: Any, unwrap_pages: bool = False) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    if unwrap_pages and isinstance(raw.get("pages"), dict):
        raw = raw["pages"]
    return {str(k): v for k, v in raw.items()}


def normalize_wires(raw: Any) -> dict[str, list[Any]]:
    """Normalize wires map so each page maps to a list of wire objects."""
    if not isinstance(raw, dict):
        return {}
    if isinstance(raw.get("pages"), dict):
        raw = raw["pages"]
    out: dict[str, list[Any]] = {}
    for k, v in raw.items():
        if isinstance(v, list):
            out[str(k)] = v
        elif isinstance(v, dict) and isinstance(v.get("wires"), list):
            out[str(k)] = v["wires"]
    return out


def count_page_items(data: dict[str, Any], list_keys: tuple[str, ...]) -> tuple[int, int]:
    """Count (pages_with_items, total_items) for page-keyed dicts or lists."""
    pages_with_items = 0
    total_items = 0
    for page_data in data.values():
        items: list[Any] | None = None
        if isinstance(page_data, list):
            items = page_data
        elif isinstance(page_data, dict):
            for key in list_keys:
                val = page_data.get(key)
                if isinstance(val, list):
                    items = val
                    break
        if items:
            pages_with_items += 1
            total_items += len(items)
    return pages_with_items, total_items


def count_review(review: dict[str, Any]) -> tuple[int, int]:
    """Return (verified_count, total_entries)."""
    verified = 0
    for entry in review.values():
        if isinstance(entry, dict) and entry.get("verified") is True:
            verified += 1
        elif entry is True:
            verified += 1
    return verified, len(review)


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write text atomically via a temporary file in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        last_err: OSError | None = None
        for attempt in range(5):
            try:
                os.replace(tmp_path, path)
                last_err = None
                break
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.02 * (attempt + 1))
        if last_err is not None:
            raise last_err
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def build_bundle(
    data_dir: Path | str | None = None,
    out_file: Path | str | None = None,
    pretty: bool = False,
    strict: bool = False,
    quiet: bool = False,
) -> dict[str, Any]:
    """
    Merge all 6 data/*.json files into data/pdf_app_data.js.

    Can be imported and called directly with no arguments:
        from tools.build_bundle import build_bundle
        stats = build_bundle()
    """
    resolved_data_dir = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    resolved_out_file = (
        Path(out_file) if out_file is not None else resolved_data_dir / "pdf_app_data.js"
    )

    legend_raw, has_legend = load_json(
        resolved_data_dir / "legend_dict.json", {}, strict=strict, optional=False
    )
    toc_raw, has_toc = load_json(
        resolved_data_dir / "toc.json", [], strict=strict, optional=False
    )
    hitboxes_raw, has_hitboxes = load_json(
        resolved_data_dir / "hitboxes.json", {}, strict=strict, optional=False
    )
    tracks_raw, has_tracks = load_json(
        resolved_data_dir / "tracks.json", {}, strict=False, optional=True
    )
    wires_raw, has_wires = load_json(
        resolved_data_dir / "wires.json", {}, strict=False, optional=True
    )
    review_raw, has_review = load_json(
        resolved_data_dir / "review_status.json", {}, strict=False, optional=True
    )

    legend = normalize_legend(legend_raw)
    toc = normalize_toc(toc_raw)
    hitboxes = normalize_page_map(hitboxes_raw, unwrap_pages=True)
    tracks = normalize_page_map(tracks_raw, unwrap_pages=False)
    wires = normalize_wires(wires_raw)
    review = normalize_page_map(review_raw, unwrap_pages=False)

    dump_kwargs: dict[str, Any] = {
        "ensure_ascii": False,
        "indent": 2 if pretty else None,
    }
    if not pretty:
        dump_kwargs["separators"] = (",", ":")

    # Escape </script> defensively in case any string ever contains it
    def to_js(obj: Any) -> str:
        return json.dumps(obj, **dump_kwargs).replace("</", "<\\/")

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    header = (
        "// Auto-generated by tools/build_bundle.py — do not edit manually.\n"
        f"// Generated at: {generated_at}\n"
        "// Globals: PDF_LEGEND, PDF_TOC, PDF_HITBOXES, PDF_TRACKS, PDF_WIRES, PDF_REVIEW\n\n"
    )

    content = (
        header
        + f"var PDF_LEGEND = {to_js(legend)};\n"
        + f"var PDF_TOC = {to_js(toc)};\n"
        + f"var PDF_HITBOXES = {to_js(hitboxes)};\n"
        + f"var PDF_TRACKS = {to_js(tracks)};\n"
        + f"var PDF_WIRES = {to_js(wires)};\n"
        + f"var PDF_REVIEW = {to_js(review)};\n"
    )

    atomic_write_text(resolved_out_file, content, encoding="utf-8")

    hb_pages, hb_total = count_page_items(hitboxes, ("items",))
    tr_pages, tr_total = count_page_items(tracks, ("tracks", "columns", "marks", "items"))
    wr_pages, wr_total = count_page_items(wires, ("wires", "connections", "edges", "items"))
    rv_verified, rv_total = count_review(review)

    size_bytes = resolved_out_file.stat().st_size
    size_kb = round(size_bytes / 1024.0, 1)

    summary: dict[str, Any] = {
        "ok": True,
        "out_file": str(resolved_out_file),
        "generated_at": generated_at,
        "size_bytes": size_bytes,
        "size_kb": size_kb,
        "sources": {
            "legend_dict.json": has_legend,
            "toc.json": has_toc,
            "hitboxes.json": has_hitboxes,
            "tracks.json": has_tracks,
            "wires.json": has_wires,
            "review_status.json": has_review,
        },
        "stats": {
            "legend": {
                "components": len(legend.get("components", {})),
                "grounds": len(legend.get("grounds", {})),
                "plus_nodes": len(legend.get("plus_nodes", {})),
                "terminals": len(legend.get("terminals", {})),
                "fuses_ce1": len(legend.get("fuses_ce1", {})),
                "fuses_ce2": len(legend.get("fuses_ce2", {})),
            },
            "toc_pages": len(toc),
            "hitboxes": {"pages": hb_pages, "total_pages": len(hitboxes), "items": hb_total},
            "tracks": {"pages": tr_pages, "total_pages": len(tracks), "items": tr_total},
            "wires": {"pages": wr_pages, "total_pages": len(wires), "items": wr_total},
            "review": {"verified": rv_verified, "total": rv_total},
        },
    }

    if not quiet:
        print(f"[OK] Built bundle: {resolved_out_file} ({size_kb:.1f} KB)")
        print(
            f"     Legend   ({'loaded' if has_legend else 'empty'}): "
            f"components={len(legend.get('components', {}))}, "
            f"grounds={len(legend.get('grounds', {}))}, "
            f"plus_nodes={len(legend.get('plus_nodes', {}))}, "
            f"fuses_ce1={len(legend.get('fuses_ce1', {}))}, "
            f"fuses_ce2={len(legend.get('fuses_ce2', {}))}, "
            f"terminals={len(legend.get('terminals', {}))}"
        )
        print(f"     TOC      ({'loaded' if has_toc else 'empty'}): {len(toc)} pages")
        print(
            f"     Hitboxes ({'loaded' if has_hitboxes else 'empty'}): "
            f"{hb_total} boxes across {hb_pages}/{len(hitboxes)} pages"
        )
        print(
            f"     Tracks   ({'loaded' if has_tracks else 'empty'}): "
            f"{tr_total} tracks across {tr_pages}/{len(tracks)} pages"
        )
        print(
            f"     Wires    ({'loaded' if has_wires else 'empty'}): "
            f"{wr_total} wires across {wr_pages}/{len(wires)} pages"
        )
        print(
            f"     Review   ({'loaded' if has_review else 'empty'}): "
            f"{rv_verified} verified / {rv_total} pages"
        )

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Merge data/*.json files into data/pdf_app_data.js"
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help="Directory containing data JSON files (default: data/)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output JS bundle path (default: <data-dir>/pdf_app_data.js)",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON with 2-space indentation",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with error if any core input JSON file (legend_dict, toc, hitboxes) is missing",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress summary output",
    )

    args = parser.parse_args()
    out_file = args.out if args.out is not None else args.data_dir / "pdf_app_data.js"
    try:
        build_bundle(
            data_dir=args.data_dir,
            out_file=out_file,
            pretty=args.pretty,
            strict=args.strict,
            quiet=args.quiet,
        )
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
