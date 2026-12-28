#!/usr/bin/env python3
"""
Local development server for g2j_electro.

Serves static files from the project root and provides local JSON API endpoints
for editing hitboxes, wire connections, and page verification status directly
into data/*.json, automatically rebuilding data/pdf_app_data.js on every save.

Standard library only.

Usage:
    python dev_server.py
    python dev_server.py --port 8000
    python dev_server.py --port 8765 --no-browser
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import urllib.parse
import webbrowser
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT_DIR / "data"

if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tools.build_bundle import atomic_write_text, build_bundle  # noqa: E402


DATA_LOCK = threading.Lock()
MAX_BODY_BYTES = 50 * 1024 * 1024  # 50 MB safety limit

RE_HITBOXES = re.compile(r"^/api/hitboxes/(\d+)$")
RE_WIRES = re.compile(r"^/api/wires/(\d+)$")
RE_REVIEW = re.compile(r"^/api/review/(\d+)$")


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path.name}")
    return data


def _save_json_dict(path: Path, data: dict[str, Any]) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, text, encoding="utf-8")


def _should_disable_cache(url_path: str) -> bool:
    return (
        url_path == "/"
        or url_path.startswith("/data/")
        or url_path.startswith("/assets/")
        or url_path.startswith("/api/")
        or url_path.endswith(".html")
    )


class DevRequestHandler(SimpleHTTPRequestHandler):
    """Static file handler + JSON persistence API for dev.html."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(ROOT_DIR), **kwargs)

    def end_headers(self) -> None:
        parsed_path = urllib.parse.urlsplit(self.path).path
        if _should_disable_cache(parsed_path):
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
        super().end_headers()

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self, allow_empty: bool = False) -> Any:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or raw_len.strip() == "":
            if allow_empty:
                return {}
            raise ValueError("Missing Content-Length header")

        try:
            content_length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header") from exc

        if content_length < 0 or content_length > MAX_BODY_BYTES:
            raise ValueError(f"Request body too large or invalid ({content_length} bytes)")

        if content_length == 0:
            if allow_empty:
                return {}
            raise ValueError("Empty JSON request body")

        raw = self.rfile.read(content_length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid JSON body: {exc}") from exc

    def do_GET(self) -> None:
        parsed_path = urllib.parse.urlsplit(self.path).path

        if parsed_path == "/api/status":
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "mode": "dev",
                    "root": str(ROOT_DIR),
                },
            )
            return

        if parsed_path.startswith("/api/"):
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"ok": False, "error": f"Unknown API endpoint: {parsed_path}"},
            )
            return

        # Strip conditional request headers on uncached paths so edits never hit 304
        if _should_disable_cache(parsed_path):
            if "If-Modified-Since" in self.headers:
                del self.headers["If-Modified-Since"]
            if "If-None-Match" in self.headers:
                del self.headers["If-None-Match"]

        try:
            super().do_GET()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_HEAD(self) -> None:
        parsed_path = urllib.parse.urlsplit(self.path).path
        if _should_disable_cache(parsed_path):
            if "If-Modified-Since" in self.headers:
                del self.headers["If-Modified-Since"]
            if "If-None-Match" in self.headers:
                del self.headers["If-None-Match"]
        try:
            super().do_HEAD()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_POST(self) -> None:
        parsed_path = urllib.parse.urlsplit(self.path).path

        if parsed_path == "/api/rebuild":
            self._handle_rebuild()
            return

        if parsed_path == "/api/legend":
            self._handle_save_legend()
            return

        m = RE_HITBOXES.match(parsed_path)
        if m:
            self._handle_save_hitboxes(int(m.group(1)))
            return

        m = RE_WIRES.match(parsed_path)
        if m:
            self._handle_save_wires(int(m.group(1)))
            return

        m = RE_REVIEW.match(parsed_path)
        if m:
            self._handle_save_review(int(m.group(1)))
            return

        self._send_json(
            HTTPStatus.NOT_FOUND,
            {"ok": False, "error": f"Unknown API endpoint: {parsed_path}"},
        )

    def _handle_rebuild(self) -> None:
        try:
            with DATA_LOCK:
                summary = build_bundle(
                    data_dir=DATA_DIR,
                    out_file=DATA_DIR / "pdf_app_data.js",
                    quiet=True,
                )
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": f"Bundle rebuild failed: {exc}"},
            )
            return

        self._send_json(HTTPStatus.OK, summary)

    def _handle_save_hitboxes(self, pdf_page: int) -> None:
        try:
            payload = self._read_json_body(allow_empty=False)
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            return

        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": 'Payload must be an object containing list field "items"'},
            )
            return

        items = payload["items"]
        width = payload.get("width")
        height = payload.get("height")

        if width is not None and not isinstance(width, (int, float)):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": '"width" must be a number'},
            )
            return
        if height is not None and not isinstance(height, (int, float)):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": '"height" must be a number'},
            )
            return

        page_key = str(pdf_page)
        hitboxes_path = DATA_DIR / "hitboxes.json"

        try:
            with DATA_LOCK:
                data = _load_json_dict(hitboxes_path)
                existing = data.get(page_key)
                entry = dict(existing) if isinstance(existing, dict) else {}
                if width is not None:
                    entry["width"] = width
                if height is not None:
                    entry["height"] = height
                entry["items"] = items
                data[page_key] = entry
                _save_json_dict(hitboxes_path, data)
                build_bundle(
                    data_dir=DATA_DIR,
                    out_file=DATA_DIR / "pdf_app_data.js",
                    quiet=True,
                )
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": f"Failed to save hitboxes: {exc}"},
            )
            return

        self._send_json(
            HTTPStatus.OK,
            {"ok": True, "page": pdf_page, "count": len(items)},
        )

    def _handle_save_wires(self, pdf_page: int) -> None:
        try:
            payload = self._read_json_body(allow_empty=False)
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            return

        if isinstance(payload, list):
            wires = payload
        elif isinstance(payload, dict) and isinstance(payload.get("wires"), list):
            wires = payload["wires"]
        else:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": 'Payload must be an object containing list field "wires"'},
            )
            return

        page_key = str(pdf_page)
        wires_path = DATA_DIR / "wires.json"

        try:
            with DATA_LOCK:
                data = _load_json_dict(wires_path)
                data[page_key] = wires
                _save_json_dict(wires_path, data)
                build_bundle(
                    data_dir=DATA_DIR,
                    out_file=DATA_DIR / "pdf_app_data.js",
                    quiet=True,
                )
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": f"Failed to save wires: {exc}"},
            )
            return

        self._send_json(
            HTTPStatus.OK,
            {"ok": True, "page": pdf_page, "count": len(wires)},
        )

    def _handle_save_review(self, pdf_page: int) -> None:
        try:
            payload = self._read_json_body(allow_empty=False)
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            return

        if not isinstance(payload, dict):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": "Payload must be a JSON object"},
            )
            return

        if "verified" in payload and not isinstance(payload["verified"], bool):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": '"verified" must be a boolean'},
            )
            return

        if "note" in payload and payload["note"] is not None and not isinstance(payload["note"], str):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": '"note" must be a string'},
            )
            return

        page_key = str(pdf_page)
        review_path = DATA_DIR / "review_status.json"
        updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        try:
            with DATA_LOCK:
                data = _load_json_dict(review_path)
                existing = data.get(page_key)
                prev = existing if isinstance(existing, dict) else {}

                verified = (
                    payload["verified"]
                    if "verified" in payload
                    else bool(prev.get("verified", False))
                )
                if "note" in payload:
                    note = "" if payload["note"] is None else payload["note"]
                else:
                    note = str(prev.get("note", ""))

                review_entry: dict[str, Any] = {
                    "verified": verified,
                    "note": note,
                    "updated_at": updated_at,
                }
                data[page_key] = review_entry
                _save_json_dict(review_path, data)
                build_bundle(
                    data_dir=DATA_DIR,
                    out_file=DATA_DIR / "pdf_app_data.js",
                    quiet=True,
                )
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": f"Failed to save review status: {exc}"},
            )
            return

        self._send_json(
            HTTPStatus.OK,
            {"ok": True, "page": pdf_page, "review": review_entry},
        )

    def _handle_save_legend(self) -> None:
        try:
            payload = self._read_json_body(allow_empty=False)
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            return

        if not isinstance(payload, dict):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": "Payload must be a JSON object"},
            )
            return

        section = payload.get("section")
        code = payload.get("code")
        name = payload.get("name")

        allowed_sections = {
            "components",
            "grounds",
            "plus_nodes",
            "terminals",
            "fuses_ce1",
            "fuses_ce2",
            "fusebox_connectors_ce1",
            "fusebox_connectors_ce2",
            "relays_ref",
        }
        if section not in allowed_sections:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": f"Unsupported legend section: {section}"},
            )
            return
        if not isinstance(code, str) or not code.strip():
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": '"code" must be a non-empty string'},
            )
            return
        if not isinstance(name, str) or not name.strip():
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": '"name" must be a non-empty string'},
            )
            return

        code = code.strip()
        name = name.strip()
        legend_path = DATA_DIR / "legend_dict.json"

        try:
            with DATA_LOCK:
                data = _load_json_dict(legend_path)
                table = data.get(section)
                if not isinstance(table, dict):
                    table = {}
                    data[section] = table

                if section == "components":
                    prev = table.get(code)
                    entry = dict(prev) if isinstance(prev, dict) else {}
                    entry["name"] = name
                    if "category" not in entry:
                        entry["category"] = payload.get("category") or "other"
                    table[code] = entry
                elif section in ("fuses_ce1", "fuses_ce2"):
                    prev = table.get(code)
                    entry = dict(prev) if isinstance(prev, dict) else {}
                    entry["name"] = name
                    if "amps" in payload and isinstance(payload["amps"], str):
                        entry["amps"] = payload["amps"].strip()
                    elif "amps" not in entry:
                        entry["amps"] = ""
                    if "color" in payload and isinstance(payload["color"], str):
                        entry["color"] = payload["color"].strip()
                    elif "color" not in entry:
                        entry["color"] = ""
                    table[code] = entry
                else:
                    table[code] = name

                _save_json_dict(legend_path, data)
                build_bundle(
                    data_dir=DATA_DIR,
                    out_file=DATA_DIR / "pdf_app_data.js",
                    quiet=True,
                )
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": f"Failed to save legend_dict.json: {exc}"},
            )
            return

        self._send_json(
            HTTPStatus.OK,
            {"ok": True, "section": section, "code": code, "name": name},
        )


def run_server(host: str = "127.0.0.1", port: int = 8000, open_browser: bool = True) -> None:
    server = ThreadingHTTPServer((host, port), DevRequestHandler)
    dev_url = f"http://{host}:{port}/dev.html"
    prod_url = f"http://{host}:{port}/index.html"

    print("============================================================")
    print("  g2j_electro - Local Dev Server")
    print("============================================================")
    print(f"  Root       : {ROOT_DIR}")
    print(f"  Dev Editor : {dev_url}")
    print(f"  Prod View  : {prod_url}")
    print("  Press Ctrl+C to stop.")
    print("============================================================")
    sys.stdout.flush()

    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(dev_url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[INFO] Shutting down dev server...")
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the local g2j_electro dev server with live JSON persistence."
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host interface to bind (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="TCP port to listen on (default: 8000)",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open /dev.html in the default browser",
    )
    args = parser.parse_args()
    run_server(host=args.host, port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
