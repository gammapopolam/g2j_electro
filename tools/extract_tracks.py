"""Extract current-track number axes (data/tracks.json) and floating cross-reference
track boxes [70], [149], etc. (appended into data/hitboxes.json) for all 41 upright
VW Golf II / Jetta II wiring diagram pages (PDF pages 19..59).

Usage:
    python tools/extract_tracks.py
    python tools/extract_tracks.py --pages 19,50,51 --no-save
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.join(ROOT, "tools") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tools"))

from detect_hitboxes import (
    PageLayout,
    batch_recognize_crops,
    box_iou,
    detect_layout,
    detect_visual_shapes,
    fix_digits,
    make_prefix_suffix,
    parse_pages,
)

DEFAULT_IMG_DIR = os.path.join(ROOT, "assets", "pdf_upright")
DEFAULT_TOC = os.path.join(ROOT, "data", "toc.json")
DEFAULT_HITBOXES = os.path.join(ROOT, "data", "hitboxes.json")
DEFAULT_TRACKS_OUT = os.path.join(ROOT, "data", "tracks.json")


def load_page_groups(toc_path: str) -> Dict[int, str]:
    groups: Dict[int, str] = {}
    if os.path.exists(toc_path):
        with open(toc_path, "r", encoding="utf-8") as f:
            toc = json.load(f)
        for entry in toc:
            groups[int(entry["pdf_page"])] = str(entry.get("group", "unknown"))
    return groups


def get_half_group(page_num: int, half_idx: int, num_halves: int, page_groups: Dict[int, str]) -> str:
    if page_num == 50:
        return "ce1_87_plus" if half_idx == 0 else "ce2_89_plus"
    return page_groups.get(page_num, "unknown")


def parse_strict_int(raw: str, allow_single_l: bool = True) -> Optional[int]:
    """Parse an OCR string into an integer 1..250 without turning unrelated single letters into numbers."""
    if not raw:
        return None
    t = unicodedata.normalize("NFKC", raw).strip()
    t = re.sub(r"^[^0-9A-Za-z|]+", "", t)
    t = re.sub(r"[^0-9A-Za-z|]+$", "", t)
    if not t or len(t) > 4:
        return None
    # Single-char: only real digits or 'l'/'I'/'|' -> '1'
    if len(t) == 1:
        if t.isdigit():
            val = int(t)
            return val if 1 <= val <= 9 else None
        if allow_single_l and t in {"l", "I", "|"}:
            return 1
        return None
    # Multi-char: require majority of characters to be actual digits (prevents 'S1', 'B2', 'K7', 'BO' -> digits)
    n_digits = sum(ch.isdigit() for ch in t)
    if n_digits == 0:
        return None
    if len(t) == 2 and n_digits < 1:
        return None
    if len(t) >= 3 and n_digits < 2:
        return None
    # Only fix safe digit-lookalikes (never turn K, M, R, A, E, F, G, H, J, N, P, Q, T, V, W, X)
    safe_map = str.maketrans({
        "O": "0", "o": "0", "D": "0",
        "l": "1", "I": "1", "i": "1", "|": "1",
        "S": "5", "s": "5",
        "Z": "2", "z": "2",
        "B": "8",
    })
    d = t.translate(safe_map)
    if not d.isdigit():
        return None
    val = int(d)
    if 1 <= val <= 250:
        return val
    return None


# ---------------- Part 1: Track Axis Detection ----------------

def detect_grey_bar_segments(
    img: np.ndarray,
    blur: np.ndarray,
    hx0: int,
    hx1: int,
    yg: int,
    s: float,
) -> List[Tuple[int, int]]:
    """Find the horizontal [bx0, bx1] span(s) of the bottom grey track bar in a diagram half."""
    H, W = img.shape[:2]
    b = img[:, :, 0].astype(np.int16)
    r = img[:, :, 2].astype(np.int16)
    is_blue = ((b - r) > 40) & (b > 110)

    y0 = max(0, int(yg + 8 * s))
    y1 = min(H, int(yg + 34 * s))
    band_blur = blur[y0:y1, hx0:hx1]
    band_blue = is_blue[y0:y1, hx0:hx1].mean(axis=0) > 0.20
    col_med = np.median(band_blur, axis=0)
    in_bar = (col_med < 224) & (~band_blue)

    # Smooth small gaps <= 20*s inside the grey bar
    mask_u8 = in_bar.astype(np.uint8).reshape(1, -1) * 255
    mask_u8 = cv2.morphologyEx(mask_u8, cv2.MORPH_CLOSE, np.ones((1, max(15, int(24 * s))), np.uint8))
    mask_u8 = cv2.morphologyEx(mask_u8, cv2.MORPH_OPEN, np.ones((1, max(25, int(45 * s))), np.uint8))
    in_clean = mask_u8.ravel() > 0

    segs: List[Tuple[int, int]] = []
    i = 0
    n = len(in_clean)
    while i < n:
        if in_clean[i]:
            j = i
            while j < n and in_clean[j]:
                j += 1
            if (j - i) >= int(90 * s):
                segs.append((hx0 + i, hx0 + j - 1))
            i = j
        else:
            i += 1
    if not segs:
        return [(hx0, hx1)]
    return segs


def fit_consecutive_tracks(
    obs: List[Tuple[int, Optional[int], str, float]],
    s: float,
) -> Dict[int, int]:
    """Fit a clean, unbroken consecutive integer track sequence from raw (x, parsed_int, raw, conf) observations.

    Returns {track_num: x_center}.
    """
    if not obs:
        return {}
    obs = sorted(obs, key=lambda o: o[0])
    valid_idxs = [i for i, o in enumerate(obs) if o[1] is not None]
    if not valid_idxs:
        return {}
    if len(valid_idxs) == 1:
        i = valid_idxs[0]
        return {int(obs[i][1]): int(obs[i][0])}

    # Dynamic programming for longest valid increasing chain of observations
    # Edge i -> j allowed if x_j > x_i, 1 <= v_j - v_i <= 4, and step = (x_j - x_i) / dv in [12*s, 260*s]
    n = len(valid_idxs)
    dp_score = [1.0 + 0.1 * obs[idx][3] for idx in valid_idxs]
    dp_prev = [-1] * n

    for b_i in range(n):
        jb = valid_idxs[b_i]
        xb, vb, _, scb = obs[jb]
        assert vb is not None
        for a_i in range(b_i):
            ja = valid_idxs[a_i]
            xa, va, _, _ = obs[ja]
            assert va is not None
            dv = vb - va
            if not (1 <= dv <= 4):
                continue
            dx = xb - xa
            if dx < 12 * s:
                continue
            step = dx / dv
            if not (13 * s <= step <= 440 * s):
                continue
            # Prefer exact dv == 1 jumps strongly over skipped jumps
            bonus = 1.0 if dv == 1 else (0.75 if dv == 2 else 0.5)
            cand = dp_score[a_i] + bonus + 0.1 * scb
            if cand > dp_score[b_i]:
                dp_score[b_i] = cand
                dp_prev[b_i] = a_i

    best_end = max(range(n), key=lambda k: dp_score[k])
    chain_pos: List[int] = []
    cur = best_end
    while cur != -1:
        chain_pos.append(valid_idxs[cur])
        cur = dp_prev[cur]
    chain_pos.reverse()

    # Build initial mapping from anchor chain
    anchors: List[Tuple[int, int]] = [(int(obs[idx][1]), int(obs[idx][0])) for idx in chain_pos]
    used_obs = set(chain_pos)

    # Compute typical spacing between consecutive tracks
    unit_steps = [
        (anchors[k + 1][1] - anchors[k][1]) / (anchors[k + 1][0] - anchors[k][0])
        for k in range(len(anchors) - 1)
    ]
    med_step = float(np.median(unit_steps)) if unit_steps else 60.0 * s

    tracks: Dict[int, int] = {v: x for v, x in anchors}

    # Fill any interior missing integers between anchors using unassigned blobs or linear interpolation
    for k in range(len(anchors) - 1):
        v0, x0 = anchors[k]
        v1, x1 = anchors[k + 1]
        if v1 - v0 <= 1:
            continue
        gap_n = v1 - v0
        # Collect unassigned observations strictly between x0 and x1
        mid_cands = [
            idx for idx in range(len(obs))
            if idx not in used_obs and (x0 + 8 * s) < obs[idx][0] < (x1 - 8 * s)
        ]
        for m in range(v0 + 1, v1):
            x_exp = x0 + (x1 - x0) * (m - v0) / gap_n
            # Look for an unassigned blob close to x_exp
            best_idx = None
            best_dist = 0.45 * ((x1 - x0) / gap_n) + 12 * s
            for idx in mid_cands:
                if idx in used_obs:
                    continue
                d = abs(obs[idx][0] - x_exp)
                # Boost match if raw digits share suffix/prefix with str(m) (e.g. '27' for '127')
                raw_d = re.sub(r"[^0-9]", "", fix_digits(unicodedata.normalize("NFKC", obs[idx][2])))
                eff_d = d * 0.55 if (raw_d and (str(m).endswith(raw_d) or str(m).startswith(raw_d))) else d
                if eff_d < best_dist:
                    best_dist = eff_d
                    best_idx = idx
            if best_idx is not None:
                tracks[m] = int(obs[best_idx][0])
                used_obs.add(best_idx)
            else:
                tracks[m] = int(round(x_exp))

    # Check left & right boundary extensions (e.g., clipped '12' after '119' -> '120' on p30L, or misread first/last track)
    def try_extend_end(direction: int) -> None:
        # direction = -1 (left), +1 (right)
        for _ in range(3):
            cur_v = min(tracks) if direction == -1 else max(tracks)
            cur_x = tracks[cur_v]
            target_v = cur_v + direction
            if target_v < 1:
                break
            best_idx = None
            best_d = 1e9
            for idx, (ox, ov, raw, sc) in enumerate(obs):
                if idx in used_obs:
                    continue
                dx = (cur_x - ox) if direction == -1 else (ox - cur_x)
                if not (0.28 * med_step <= dx <= 1.85 * med_step):
                    continue
                raw_d = re.sub(r"[^0-9]", "", fix_digits(unicodedata.normalize("NFKC", raw)))
                ts = str(target_v)
                # Accept if exact match, suffix/prefix match (e.g. '12' for '120', '1' for '11'), or 1-digit edit distance
                plausible = False
                if ov == target_v:
                    plausible = True
                elif raw_d and (ts.startswith(raw_d) or ts.endswith(raw_d) or raw_d.endswith(ts)):
                    plausible = True
                elif raw_d and len(raw_d) == len(ts) and sum(a != b for a, b in zip(raw_d, ts)) <= 1:
                    plausible = True
                if plausible and abs(dx - med_step) < best_d:
                    best_d = abs(dx - med_step)
                    best_idx = idx
            if best_idx is not None:
                tracks[target_v] = int(obs[best_idx][0])
                used_obs.add(best_idx)
            else:
                break

    try_extend_end(-1)
    try_extend_end(+1)

    return dict(sorted(tracks.items()))


def extract_page_tracks(
    page_num: int,
    img: np.ndarray,
    lay: PageLayout,
    ocr: RapidOCR,
    prefix: np.ndarray,
    suffix: np.ndarray,
    page_groups: Dict[int, str],
) -> Dict[str, Any]:
    H, W = img.shape[:2]
    s = W / 2200.0
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 1.2)

    x_left_lim = max(int(0.045 * W), lay.x_min - int(55 * s))
    raw_halves = (
        [(x_left_lim, lay.x_max, lay.y_gnd_left)]
        if lay.is_single_diagram
        else [
            (x_left_lim, W // 2, lay.y_gnd_left),
            (W // 2, lay.x_max, lay.y_gnd_right),
        ]
    )

    out_halves: List[Dict[str, Any]] = []
    gline_ys: List[int] = []

    for h_idx, (hx0, hx1, yg) in enumerate(raw_halves):
        group = get_half_group(page_num, h_idx, len(raw_halves), page_groups)
        bar_segs = detect_grey_bar_segments(img, blur, hx0, hx1, yg, s)

        for bx0, bx1 in bar_segs:
            # Allow a tiny right overhang (+10*s within half bounds) in case the last track number sits at the grey bar edge (e.g. p30L 120)
            bx1 = min(hx1, bx1 + int(10 * s))
            # Find exact black horizontal ground line near yg
            y_lo, y_hi = max(0, int(yg - 12 * s)), min(H, int(yg + 16 * s))
            row_med = np.median(gray[y_lo:y_hi, bx0:bx1], axis=1)
            gline_y = y_lo + int(np.argmin(row_med))
            gline_ys.append(gline_y)

            sy0 = max(0, int(gline_y + 4 * s))
            sy1 = min(H, int(gline_y + 40 * s))
            strip_b = blur[sy0:sy1, bx0:bx1]
            bg = float(np.percentile(strip_b, 80))
            thresh = min(158.0, max(95.0, bg - 40.0))
            dark = (strip_b < thresh).astype(np.uint8) * 255
            h_ln = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((1, max(16, int(28 * s))), np.uint8))
            dark = cv2.bitwise_and(dark, cv2.bitwise_not(cv2.dilate(h_ln, np.ones((3, 3), np.uint8))))

            # Moderate horizontal close so multi-digit numbers merge without merging tight adjacent numbers (p33L 12 13 14 15)
            kw = max(5, int(round(6.5 * s)))
            kh = max(3, int(round(4.0 * s)))
            grp = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, np.ones((kh, kw), np.uint8))
            num, _, stats, _ = cv2.connectedComponentsWithStats(grp)

            raw_blobs: List[Tuple[int, int, int, int]] = []
            for i in range(1, num):
                x, y, w, h, area = stats[i]
                if int(8 * s) <= h <= int(30 * s) and int(3 * s) <= w <= int(95 * s) and area >= int(14 * s * s):
                    raw_blobs.append((x, y, w, h))
            raw_blobs.sort(key=lambda b: b[0])

            # Merge tiny split digits within one 2-3 digit number (e.g. '1' + '07' on 1588px p30L)
            # Only merge if gap <= 8.5*s and merged width <= 46*s and vertical centers align
            blobs: List[Tuple[int, int, int, int]] = []
            for b in raw_blobs:
                if blobs:
                    px, py, pw, ph = blobs[-1]
                    gap = b[0] - (px + pw)
                    comb_w = (b[0] + b[2]) - px
                    vy_diff = abs((py + ph / 2.0) - (b[1] + b[3] / 2.0))
                    if gap <= 8.5 * s and comb_w <= 46 * s and vy_diff <= 5 * s:
                        ny0 = min(py, b[1])
                        ny1 = max(py + ph, b[1] + b[3])
                        blobs[-1] = (px, ny0, comb_w, ny1 - ny0)
                        continue
                blobs.append(b)

            crops: List[np.ndarray] = []
            for x, y, w, h in blobs:
                pad = max(3, int(round(4 * s)))
                cx0 = max(0, bx0 + x - pad)
                cy0 = max(0, sy0 + y - pad)
                cx1 = min(W, bx0 + x + w + pad)
                cy1 = min(H, sy0 + y + h + pad)
                sub_b = blur[cy0:cy1, cx0:cx1]
                hi = float(np.percentile(sub_b, 85))
                lo = max(10.0, hi - 120.0)
                st = np.clip((sub_b.astype(np.float32) - lo) * (255.0 / max(25.0, hi - lo)), 0, 255).astype(np.uint8)
                crops.append(cv2.cvtColor(st, cv2.COLOR_GRAY2BGR))

            recs = batch_recognize_crops(ocr, crops, prefix, suffix, use_prefix=True)
            obs: List[Tuple[int, Optional[int], str, float]] = []
            for (x, y, w, h), (txt, sc) in zip(blobs, recs):
                cx = int(round(bx0 + x + w / 2.0))
                t_norm = unicodedata.normalize("NFKC", txt).strip()
                # Handle accidentally merged 2-number blob like "1213" or "14 15"
                digits_only = fix_digits(re.sub(r"[^0-9A-Za-z]", "", t_norm))
                if digits_only.isdigit() and len(digits_only) == 4 and w >= 28 * s:
                    v1, v2 = int(digits_only[:2]), int(digits_only[2:])
                    if v2 == v1 + 1 and 10 <= v1 <= 99:
                        obs.append((int(round(bx0 + x + w * 0.25)), v1, digits_only[:2], sc))
                        obs.append((int(round(bx0 + x + w * 0.75)), v2, digits_only[2:], sc))
                        continue
                val = parse_strict_int(t_norm, allow_single_l=True)
                obs.append((cx, val, t_norm, sc))

            # Check for internal sequence restart inside a single continuous grey bar (e.g. p35R: 1,2 then 1..13)
            sub_obs_groups = split_restarted_observations(obs, s)
            for sub_obs in sub_obs_groups:
                fitted = fit_consecutive_tracks(sub_obs, s)
                if not fitted:
                    continue
                xs_t = list(fitted.values())
                # Refine half x_min / x_max tightly around bar & actual tracks
                seg_xmin = max(bx0, min(xs_t) - int(60 * s))
                seg_xmax = min(bx1, max(xs_t) + int(60 * s))
                if len(sub_obs_groups) == 1 and (max(xs_t) - min(xs_t)) > 0.45 * (bx1 - bx0):
                    seg_xmin, seg_xmax = bx0, bx1
                out_halves.append({
                    "group": group,
                    "x_min": int(seg_xmin),
                    "x_max": int(seg_xmax),
                    "y_ground": int(gline_y),
                    "tracks": {str(k): int(v) for k, v in fitted.items()},
                })

    page_yg = int(round(float(np.mean(gline_ys)))) if gline_ys else int(lay.y_gnd_left)
    return {
        "y_ground": page_yg,
        "halves": out_halves,
    }


def split_restarted_observations(
    obs: List[Tuple[int, Optional[int], str, float]],
    s: float,
) -> List[List[Tuple[int, Optional[int], str, float]]]:
    """Detect if a single half contains two separate sub-diagrams whose track numbers restart at 1 (e.g. p35R)."""
    valid = [(i, o[0], o[1]) for i, o in enumerate(obs) if o[1] is not None]
    if len(valid) < 5:
        return [obs]
    # Look for a drop from v >= 2 back to v == 1 followed by ascending 2, 3... with a noticeable x gap
    for k in range(2, len(valid) - 2):
        prev_idx, prev_x, prev_v = valid[k - 1]
        cur_idx, cur_x, cur_v = valid[k]
        nxt_idx, nxt_x, nxt_v = valid[k + 1]
        if cur_v == 1 and prev_v >= 2 and nxt_v in (2, 3) and (cur_x - prev_x) >= 95 * s:
            # Verify prefix before cur_idx is itself a valid short ascending sequence starting at 1
            pref_vals = [v for _, _, v in valid[:k]]
            if pref_vals[0] == 1 and all(pref_vals[m] < pref_vals[m + 1] for m in range(len(pref_vals) - 1)):
                return [obs[:cur_idx], obs[cur_idx:]]
    return [obs]


# ---------------- Part 2: Cross-Reference Track Boxes (track_ref) ----------------

def find_exact_interior(sub: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Locate the 4 black edges of a track_ref rectangle inside `sub` and return
    (raw_rgb_interior, max_bg_stretched_interior) strictly inside the frame."""
    h, w = sub.shape[:2]
    g = cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY)
    row_dark = (g < 145).mean(axis=1)
    col_dark = (g < 145).mean(axis=0)

    top_lim = max(2, int(h * 0.40))
    bot_start = min(h - 2, max(top_lim, int(h * 0.60)))
    lef_lim = max(2, int(w * 0.35))
    rig_start = min(w - 2, max(lef_lim, int(w * 0.65)))

    top_r = int(np.argmax(row_dark[:top_lim]))
    bot_r = bot_start + int(np.argmax(row_dark[bot_start:]))
    lef_c = int(np.argmax(col_dark[:lef_lim]))
    rig_c = rig_start + int(np.argmax(col_dark[rig_start:]))

    while top_r < bot_r - 6 and row_dark[top_r] > 0.48:
        top_r += 1
    while bot_r > top_r + 6 and row_dark[bot_r] > 0.48:
        bot_r -= 1
    while lef_c < rig_c - 6 and col_dark[lef_c] > 0.48:
        lef_c += 1
    while rig_c > lef_c + 6 and col_dark[rig_c] > 0.48:
        rig_c -= 1

    y0 = min(bot_r - 4, top_r + 1)
    y1 = max(y0 + 4, bot_r)
    x0 = min(rig_c - 4, lef_c + 1)
    x1 = max(x0 + 4, rig_c)
    inner = sub[y0:y1, x0:x1]

    bg_ch = np.maximum(inner[:, :, 0], inner[:, :, 1]).astype(np.float32)
    hi = float(np.percentile(bg_ch, 85))
    lo = max(5.0, hi - 130.0)
    st = np.clip((bg_ch - lo) * (255.0 / max(25.0, hi - lo)), 0, 255).astype(np.uint8)
    return inner, cv2.cvtColor(st, cv2.COLOR_GRAY2BGR)


def clean_tight_interior(sub: np.ndarray) -> np.ndarray:
    """Erase border-connected dark pixels and crop tightly around isolated interior ink (catches single-digit '1')."""
    h, w = sub.shape[:2]
    bg_ch = ((sub[:, :, 0].astype(np.float32) + sub[:, :, 1].astype(np.float32)) * 0.5)
    bg_val = float(np.percentile(bg_ch, 88))
    dark = (bg_ch < min(178.0, bg_val - 42.0)).astype(np.uint8)
    num, labels, stats, _ = cv2.connectedComponentsWithStats(dark, connectivity=8)
    keep = np.zeros_like(dark, dtype=bool)
    for i in range(1, num):
        x, y, cw, ch, area = stats[i]
        if x <= 1 or y <= 1 or (x + cw) >= w - 1 or (y + ch) >= h - 1:
            continue
        if area < 4:
            continue
        keep[labels == i] = True
    if not keep.any():
        return sub
    ys, xs = np.where(keep)
    y0, y1 = max(0, int(ys.min()) - 2), min(h, int(ys.max()) + 3)
    x0, x1 = max(0, int(xs.min()) - 2), min(w, int(xs.max()) + 3)
    border_mask = (dark > 0) & (~keep)
    hi = bg_val
    lo = max(10.0, hi - 140.0)
    st = np.clip((bg_ch - lo) * (255.0 / max(25.0, hi - lo)), 0, 255).astype(np.uint8)
    st[border_mask] = 255
    return cv2.cvtColor(st[y0:y1, x0:x1], cv2.COLOR_GRAY2BGR)


def detect_track_ref_candidates(
    img: np.ndarray,
    lay: PageLayout,
    shapes: Dict[str, List[Tuple[int, int, int, int]]],
    existing_items: List[Dict[str, Any]],
) -> List[Tuple[int, int, int, int]]:
    """Detect candidate floating cross-reference rectangular boxes via both tinted-fill and closed-cavity detectors."""
    H, W = img.shape[:2]
    s = W / 2200.0
    b = img[:, :, 0].astype(np.int16)
    g = img[:, :, 1].astype(np.int16)
    r = img[:, :, 2].astype(np.int16)
    v = np.max(img, axis=2)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    active = np.zeros((H, W), dtype=bool)
    for hx0, hx1, yfb, yg in (
        [(lay.x_min, lay.x_max, lay.y_fb_left, lay.y_gnd_left)]
        if lay.is_single_diagram
        else [
            (lay.x_min, W // 2, lay.y_fb_left, lay.y_gnd_left),
            (W // 2, lay.x_max, lay.y_fb_right, lay.y_gnd_right),
        ]
    ):
        active[int(yfb + 14 * s):int(yg - 3 * s), hx0:hx1] = True

    # Exclusion mask: yellow clusters, large cyan component boxes, red circles, yellow bulbs, and existing non-track_ref hitboxes
    excl_boxes: List[Tuple[int, int, int, int]] = []
    for k in ("cyan_boxes", "yellow_clusters", "red_circles", "yellow_bulbs"):
        excl_boxes.extend(shapes.get(k, []))
    for it in existing_items:
        if it.get("type") == "track_ref":
            continue
        excl_boxes.append((int(it["x"]), int(it["y"]), int(it["w"]), int(it["h"])))

    def is_excluded(bx: int, by: int, bw: int, bh: int) -> bool:
        cx, cy = bx + bw / 2.0, by + bh / 2.0
        for ex, ey, ew, eh in excl_boxes:
            if ex - 2 <= cx <= ex + ew + 2 and ey - 2 <= cy <= ey + eh + 2:
                return True
            if box_iou((bx, by, bw, bh), (ex, ey, ew, eh)) > 0.25:
                return True
        return False

    def validate_box(x: int, y: int, w: int, h: int, strict_border: float = 0.52) -> Optional[Tuple[int, int, int, int]]:
        pad = int(round(2.5 * s))
        bx0 = max(0, x - pad)
        by0 = max(0, y - pad)
        bx1 = min(W, x + w + pad)
        by1 = min(H, y + h + pad)
        bw, bh = bx1 - bx0, by1 - by0
        if not (int(16 * s) <= bw <= int(54 * s) and int(15 * s) <= bh <= int(34 * s)):
            return None
        ar = bw / max(1, bh)
        if not (0.68 <= ar <= 2.35):
            return None
        cx, cy = bx0 + bw / 2.0, by0 + bh / 2.0
        if cy <= lay.y_fb(cx) + 14 * s or (by1 >= lay.y_gnd(cx) - 2 * s):
            return None
        if is_excluded(bx0, by0, bw, bh):
            return None

        sub_v = v[by0:by1, bx0:bx1]
        sub_g = gray[by0:by1, bx0:bx1]
        rim = max(2, int(round(3.5 * s)))
        if bw <= 2 * rim + 4 or bh <= 2 * rim + 4:
            return None
        # Dark rectangular frame on all 4 edges
        top_dark = float((sub_g[:rim, :].min(axis=0) < 168).mean())
        bot_dark = float((sub_g[-rim:, :].min(axis=0) < 168).mean())
        lef_dark = float((sub_g[:, :rim].min(axis=1) < 168).mean())
        rig_dark = float((sub_g[:, -rim:].min(axis=1) < 168).mean())
        if min(top_dark, bot_dark, lef_dark, rig_dark) < strict_border:
            return None
        # Reject circles: check 4 corners of the bounding box have dark pixels near them!
        c_sz = max(3, int(round(4.5 * s)))
        corners = [
            sub_g[:c_sz, :c_sz].min() < 165,
            sub_g[:c_sz, -c_sz:].min() < 165,
            sub_g[-c_sz:, :c_sz].min() < 165,
            sub_g[-c_sz:, -c_sz:].min() < 165,
        ]
        if sum(corners) < 3:
            return None

        # Interior must contain ink (digits) AND tinted/shaded background (not pure white empty box, not red/yellow)
        in_sub = img[by0 + rim:by1 - rim, bx0 + rim:bx1 - rim]
        in_g = sub_g[rim:-rim, rim:-rim]
        bg_p80 = float(np.percentile(in_g, 80))
        ink_frac = float((in_g < min(150.0, bg_p80 - 38.0)).mean())
        if not (0.025 <= ink_frac <= 0.58):
            return None
        # Check non-ink interior pixels for cyan/greenish/greyish tint (reject yellow/red/pure white)
        non_ink = in_g >= min(155.0, bg_p80 - 25.0)
        if non_ink.sum() < 10:
            return None
        nb = float(in_sub[:, :, 0][non_ink].mean())
        ng = float(in_sub[:, :, 1][non_ink].mean())
        nr = float(in_sub[:, :, 2][non_ink].mean())
        # Reject yellow or red fills (where R significantly exceeds B)
        if (nr - nb) > 12.0:
            return None
        # Require either slight blue/green tint OR shaded grey fill (not pure bright white paper > 240)
        if not ((nb - nr >= 3.5) or (ng - nr >= 3.5) or (bg_p80 < 236.0 and nb >= nr - 4.0)):
            return None

        # Snap tightly to actual black outer frame inside [bx0..bx1, by0..by1]
        r_d = (sub_g < 160).mean(axis=1)
        c_d = (sub_g < 160).mean(axis=0)
        t_off = int(np.argmax(r_d[:max(2, int(bh * 0.35))]))
        b_off = int(bh * 0.65) + int(np.argmax(r_d[int(bh * 0.65):]))
        l_off = int(np.argmax(c_d[:max(2, int(bw * 0.30))]))
        r_off = int(bw * 0.70) + int(np.argmax(c_d[int(bw * 0.70):]))
        fx0, fy0 = bx0 + l_off, by0 + t_off
        fx1, fy1 = bx0 + r_off + 1, by0 + b_off + 1
        fw, fh = fx1 - fx0, fy1 - fy0
        if int(16 * s) <= fw <= int(54 * s) and int(15 * s) <= fh <= int(36 * s):
            return (int(fx0), int(fy0), int(fw), int(fh))
        return (int(bx0), int(by0), int(bw), int(bh))

    raw_cands: List[Tuple[int, int, int, int]] = []

    # Generator 1: Tinted cyan / greenish-cyan fill blobs
    tinted = active & (v >= 100) & (r < 232) & (((b - r) >= 8) | ((g - r) >= 8)) & ((b - r) >= 3) & ((g - r) >= 3)
    t_u8 = cv2.morphologyEx(tinted.astype(np.uint8) * 255, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    num, _, stats, _ = cv2.connectedComponentsWithStats(t_u8)
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if int(13 * s) <= w <= int(54 * s) and int(12 * s) <= h <= int(34 * s) and area >= int(80 * s * s):
            vbox = validate_box(x, y, w, h, strict_border=0.52)
            if vbox is not None:
                raw_cands.append(vbox)

    # Generator 2: Closed black-bordered rectangular cavities (catches pale scans like p30, p31, p34, p36)
    non_dark = (active & (gray >= 165)).astype(np.uint8) * 255
    num, _, stats, _ = cv2.connectedComponentsWithStats(non_dark, connectivity=4)
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if int(13 * s) <= w <= int(52 * s) and int(11 * s) <= h <= int(32 * s) and area >= int(90 * s * s):
            vbox = validate_box(x, y, w, h, strict_border=0.65)
            if vbox is not None:
                raw_cands.append(vbox)

    # Deduplicate overlapping candidates
    dedup: List[Tuple[int, int, int, int]] = []
    for box in raw_cands:
        cx, cy = box[0] + box[2] / 2.0, box[1] + box[3] / 2.0
        if any(
            box_iou(box, o) > 0.35 or (abs(cx - (o[0] + o[2] / 2.0)) < 12 * s and abs(cy - (o[1] + o[3] / 2.0)) < 12 * s)
            for o in dedup
        ):
            continue
        dedup.append(box)

    dedup.sort(key=lambda b: (b[1] // 40, b[0]))
    return dedup


def recognize_track_ref_boxes(
    img: np.ndarray,
    cands: List[Tuple[int, int, int, int]],
    ocr: RapidOCR,
    prefix: np.ndarray,
    suffix: np.ndarray,
) -> List[Tuple[Tuple[int, int, int, int], int, str, float]]:
    if not cands:
        return []
    H, W = img.shape[:2]
    crops_rgb: List[np.ndarray] = []
    crops_st: List[np.ndarray] = []
    crops_tight: List[np.ndarray] = []

    for x, y, w, h in cands:
        # Include only 1px outer context around snapped frame so adjacent wires cannot hijack find_exact_interior
        px0, py0 = max(0, x - 1), max(0, y - 1)
        px1, py1 = min(W, x + w + 1), min(H, y + h + 1)
        sub = img[py0:py1, px0:px1]
        rgb, st = find_exact_interior(sub)
        # Run tight-interior cleaner on the exact snapped box so attached vertical wires don't enter rim
        tight = clean_tight_interior(img[y:y + h, x:x + w])
        crops_rgb.append(rgb)
        crops_st.append(st)
        crops_tight.append(tight)

    rec_rgb = batch_recognize_crops(ocr, crops_rgb, prefix, suffix, use_prefix=True)
    rec_st = batch_recognize_crops(ocr, crops_st, prefix, suffix, use_prefix=True)
    rec_tight = batch_recognize_crops(ocr, crops_tight, prefix, suffix, use_prefix=True)

    accepted: List[Tuple[Tuple[int, int, int, int], int, str, float]] = []
    for box, (t1, s1), (t2, s2), (t3, s3) in zip(cands, rec_rgb, rec_st, rec_tight):
        v1 = parse_strict_int(t1, allow_single_l=True)
        v2 = parse_strict_int(t2, allow_single_l=True)
        v3 = parse_strict_int(t3, allow_single_l=True)

        # Pick best valid integer across the 3 variants:
        # 1. Raw RGB interior (`v1`) preserves thin digit strokes best (avoids over-contrasting '3' -> '8' or '5' -> '3').
        # 2. If rgb and st agree -> highest confidence.
        # 3. If both rgb and st failed (e.g. narrow single-digit '1' on p20), accept tight_ink (`v3`) if conf >= 0.55.
        chosen_v: Optional[int] = None
        chosen_raw = ""
        chosen_sc = 0.0

        if v1 is not None and v2 is not None:
            if v1 == v2:
                chosen_v, chosen_raw, chosen_sc = v1, t1.strip() or str(v1), min(0.99, max(s1, s2) + 0.08)
            elif len(str(v1)) > len(str(v2)) and s1 >= 0.48:
                chosen_v, chosen_raw, chosen_sc = v1, t1.strip(), s1
            elif len(str(v2)) > len(str(v1)) and (str(v2).endswith(str(v1)) or str(v2).startswith(str(v1))) and s2 >= 0.48:
                chosen_v, chosen_raw, chosen_sc = v2, t2.strip(), s2
            elif v3 is not None and len(str(v3)) > len(str(v1)) and (str(v3).endswith(str(v1)) or str(v3).startswith(str(v1))) and s3 >= 0.52:
                chosen_v, chosen_raw, chosen_sc = v3, t3.strip(), s3
            elif s1 >= 0.55:
                # Prefer raw RGB over contrast-stretched when both have equal length (fixes 32 vs 82, 5 vs 3!)
                chosen_v, chosen_raw, chosen_sc = v1, t1.strip(), s1
            elif v3 == v2 and s2 >= 0.50:
                chosen_v, chosen_raw, chosen_sc = v2, t2.strip(), max(s2, s3)
            else:
                chosen_v, chosen_raw, chosen_sc = (v1, t1.strip(), s1) if s1 >= s2 else (v2, t2.strip(), s2)
        elif v1 is not None and s1 >= 0.45:
            chosen_v, chosen_raw, chosen_sc = v1, t1.strip(), s1
        elif v2 is not None and s2 >= 0.48:
            chosen_v, chosen_raw, chosen_sc = v2, t2.strip(), s2
        elif v3 is not None and s3 >= 0.55:
            # Tight ink rescue (especially single-digit '1')
            chosen_v, chosen_raw, chosen_sc = v3, t3.strip(), s3

        if chosen_v is not None and chosen_sc >= 0.45:
            accepted.append((box, chosen_v, str(chosen_v), round(float(chosen_sc), 3)))

    return accepted


# ---------------- Part 3: Cross-Reference Target Resolution ----------------

@dataclass
class HalfTrackIndex:
    page: int
    half_idx: int
    group: str
    x_min: int
    x_max: int
    tracks: Dict[int, int]  # track_num -> x
    run_id: int = -1


def build_track_index(tracks_data: Dict[str, Any]) -> Tuple[List[HalfTrackIndex], Dict[str, int]]:
    """Build flat half index and assign contiguous-run IDs within each model group."""
    halves: List[HalfTrackIndex] = []
    for p_str in sorted(tracks_data.keys(), key=int):
        p = int(p_str)
        for h_idx, h in enumerate(tracks_data[p_str]["halves"]):
            tmap = {int(k): int(v) for k, v in h["tracks"].items()}
            if not tmap:
                continue
            halves.append(HalfTrackIndex(
                page=p,
                half_idx=h_idx,
                group=h["group"],
                x_min=int(h["x_min"]),
                x_max=int(h["x_max"]),
                tracks=tmap,
            ))

    # Group by model group and partition into contiguous runs
    by_group: Dict[str, List[HalfTrackIndex]] = {}
    for h in halves:
        by_group.setdefault(h.group, []).append(h)

    next_run_id = 0
    primary_run_by_group: Dict[str, int] = {}

    for grp, grp_halves in by_group.items():
        grp_halves.sort(key=lambda h: (h.page, h.x_min))
        run_sizes: Dict[int, int] = {}
        prev_max: Optional[int] = None
        cur_run = -1
        for h in grp_halves:
            h_min = min(h.tracks)
            h_max = max(h.tracks)
            # Continue current run if tracks pick up immediately (allow gap up to 3, e.g. p24R 119 -> p25L 122)
            if prev_max is not None and 1 <= (h_min - prev_max) <= 3:
                h.run_id = cur_run
            else:
                cur_run = next_run_id
                next_run_id += 1
                h.run_id = cur_run
            run_sizes[cur_run] = run_sizes.get(cur_run, 0) + len(h.tracks)
            prev_max = h_max
        if run_sizes:
            primary_run_by_group[grp] = max(run_sizes.keys(), key=lambda r: run_sizes[r])

    return halves, primary_run_by_group


def resolve_track_target(
    src_page: int,
    src_cx: float,
    target_track: int,
    halves: List[HalfTrackIndex],
    primary_run_by_group: Dict[str, int],
) -> Tuple[Optional[int], Optional[int]]:
    """Resolve target_track to (target_page, target_x) within the same model group."""
    page_halves = [h for h in halves if h.page == src_page]
    if not page_halves:
        return None, None

    # Find source half containing src_cx (or closest horizontally)
    def half_dist(h: HalfTrackIndex) -> float:
        if h.x_min <= src_cx <= h.x_max:
            return 0.0
        return min(abs(src_cx - h.x_min), abs(src_cx - h.x_max))

    src_half = min(page_halves, key=half_dist)
    grp = src_half.group
    run_id = src_half.run_id
    primary_run = primary_run_by_group.get(grp, run_id)

    # Tier 1: Same contiguous run
    tier1 = [h for h in halves if h.group == grp and h.run_id == run_id and target_track in h.tracks]
    if tier1:
        best = min(tier1, key=lambda h: abs(h.page - src_page))
        return best.page, best.tracks[target_track]

    # Tier 2: Primary (longest) run in the same group (e.g. p50L -> ce1_87_plus p44..p49)
    tier2 = [h for h in halves if h.group == grp and h.run_id == primary_run and target_track in h.tracks]
    if tier2:
        best = min(tier2, key=lambda h: abs(h.page - src_page))
        return best.page, best.tracks[target_track]

    # Tier 3: Any other half in the same group (nearest by page)
    tier3 = [h for h in halves if h.group == grp and target_track in h.tracks]
    if tier3:
        best = min(tier3, key=lambda h: abs(h.page - src_page))
        return best.page, best.tracks[target_track]

    return None, None


# ---------------- Main ----------------

def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Extract track axes and track_ref boxes across all upright diagram pages.")
    parser.add_argument("--pages", default="19-59", help="Pages to process (default: 19-59)")
    parser.add_argument("--img-dir", default=DEFAULT_IMG_DIR)
    parser.add_argument("--toc", default=DEFAULT_TOC)
    parser.add_argument("--hitboxes", default=DEFAULT_HITBOXES)
    parser.add_argument("--tracks-out", default=DEFAULT_TRACKS_OUT)
    parser.add_argument("--no-save", action="store_true")
    args = parser.parse_args()

    t0 = time.time()
    pages = parse_pages(args.pages)
    page_groups = load_page_groups(args.toc)

    with open(args.hitboxes, "r", encoding="utf-8") as f:
        hitboxes: Dict[str, Any] = json.load(f)

    ocr = RapidOCR(
        box_thresh=0.20,
        text_score=0.20,
        use_angle_cls=False,
        intra_op_num_threads=4,
        inter_op_num_threads=1,
    )
    prefix, suffix = make_prefix_suffix()

    tracks_data: Dict[str, Any] = {}
    raw_refs_by_page: Dict[int, List[Tuple[Tuple[int, int, int, int], int, str, float]]] = {}

    for p in pages:
        img_path = os.path.join(args.img_dir, f"page_{p:02d}.jpg")
        img = cv2.imread(img_path)
        if img is None:
            raise FileNotFoundError(img_path)
        lay = detect_layout(img)
        shapes = detect_visual_shapes(img, lay)

        # Strip any previous track_ref items for idempotency
        p_key = str(p)
        existing_items = [it for it in hitboxes.get(p_key, {}).get("items", []) if it.get("type") != "track_ref"]

        # 1. Track axis
        t_info = extract_page_tracks(p, img, lay, ocr, prefix, suffix, page_groups)
        tracks_data[p_key] = t_info

        # 2. Cross-reference boxes
        cands = detect_track_ref_candidates(img, lay, shapes, existing_items)
        refs = recognize_track_ref_boxes(img, cands, ocr, prefix, suffix)
        raw_refs_by_page[p] = refs

        h_summary = " | ".join(
            f"{h['group']}:{min(int(k) for k in h['tracks'])}..{max(int(k) for k in h['tracks'])}({len(h['tracks'])})"
            for h in t_info["halves"] if h["tracks"]
        )
        r_summary = ",".join(f"[{v}]" for _, v, _, _ in refs)
        print(f"p{p:02d} y_gnd={t_info['y_ground']:4d} | {h_summary:55s} | refs({len(refs):2d}): {r_summary}", flush=True)

    # 3. Resolve cross-reference targets across all pages
    halves_idx, primary_runs = build_track_index(tracks_data)

    total_tracks = sum(len(h["tracks"]) for p_info in tracks_data.values() for h in p_info["halves"])
    total_refs = 0
    linked_refs = 0

    for p in pages:
        p_key = str(p)
        if p_key not in hitboxes:
            continue
        clean_items = [it for it in hitboxes[p_key]["items"] if it.get("type") != "track_ref"]
        new_tr_items: List[Dict[str, Any]] = []
        for idx, ((x, y, w, h), target_track, raw, conf) in enumerate(raw_refs_by_page[p]):
            t_page, t_x = resolve_track_target(p, x + w / 2.0, target_track, halves_idx, primary_runs)
            total_refs += 1
            if t_page is not None:
                linked_refs += 1
            new_tr_items.append({
                "id": f"p{p}_tr_{idx}",
                "code": str(target_track),
                "raw": raw,
                "type": "track_ref",
                "x": int(x),
                "y": int(y),
                "w": int(w),
                "h": int(h),
                "label_box": [int(x), int(y), int(w), int(h)],
                "target_track": int(target_track),
                "target_page": int(t_page) if t_page is not None else None,
                "target_x": int(t_x) if t_x is not None else None,
                "confidence": conf,
            })
        hitboxes[p_key]["items"] = clean_items + new_tr_items

    elapsed = time.time() - t0
    print(f"\nDone in {elapsed:.1f}s: {total_tracks} tracks mapped across {len(tracks_data)} pages; "
          f"{total_refs} track_ref boxes detected ({linked_refs} linked, {total_refs - linked_refs} external/unlinked).")

    if not args.no_save:
        # Format tracks.json cleanly (page-level y_ground + halves with group, x_min, x_max, tracks)
        tracks_out_clean: Dict[str, Any] = {}
        for p_str in sorted(tracks_data.keys(), key=int):
            p_info = tracks_data[p_str]
            tracks_out_clean[p_str] = {
                "y_ground": p_info["y_ground"],
                "halves": [
                    {
                        "group": h["group"],
                        "x_min": h["x_min"],
                        "x_max": h["x_max"],
                        "tracks": h["tracks"],
                    }
                    for h in p_info["halves"]
                ],
            }
        os.makedirs(os.path.dirname(os.path.abspath(args.tracks_out)), exist_ok=True)
        with open(args.tracks_out, "w", encoding="utf-8") as f:
            json.dump(tracks_out_clean, f, ensure_ascii=False, indent=2)
        with open(args.hitboxes, "w", encoding="utf-8") as f:
            json.dump(hitboxes, f, ensure_ascii=False, indent=2)
        print(f"Saved {args.tracks_out} and updated {args.hitboxes}")


if __name__ == "__main__":
    main()
