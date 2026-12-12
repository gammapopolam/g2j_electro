"""Orthogonal color-aware wire tracer for VW Golf II / Jetta II upright wiring diagrams.

Reads:
  - assets/pdf_upright/page_XX.jpg
  - data/hitboxes.json
  - data/tracks.json

Writes:
  - data/wires.json
"""
import argparse
import collections
import json
import math
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

import cv2
import numpy as np

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
UPRIGHT_DIR = os.path.join(BASE_DIR, "assets", "pdf_upright")

VAG_COLOR_META = {
    "sw": ("Чёрный", "#1f2937"),
    "ro": ("Красный", "#dc2626"),
    "br": ("Коричневый", "#8b4513"),
    "ge": ("Жёлтый", "#eab308"),
    "bl": ("Синий", "#2563eb"),
    "gn": ("Зелёный", "#16a34a"),
    "ws": ("Белый", "#cbd5e1"),
    "gr": ("Серый", "#6b7280"),
    "li": ("Фиолетовый", "#7c3aed"),
}

CONNECTABLE_TYPES = {"component", "fusebox_pin", "ground", "plus_node", "track_ref"}
DIRS = [(0, -1), (1, 0), (0, 1), (-1, 0)]  # 0=up, 1=right, 2=down, 3=left


def classify_pixels_vag(bgr_pixels: np.ndarray) -> tuple[str, str, list[str]]:
    """Classify an Nx3 uint8 BGR sample along a wire into VAG code, RU label, and hex list."""
    if bgr_pixels is None or len(bgr_pixels) < 8:
        return "sw", "Чёрный", [VAG_COLOR_META["sw"][1]]

    hsv = cv2.cvtColor(bgr_pixels.reshape(-1, 1, 3), cv2.COLOR_BGR2HSV).reshape(-1, 3)
    h = hsv[:, 0].astype(np.int32)
    s = hsv[:, 1].astype(np.int32)
    v = hsv[:, 2].astype(np.int32)

    # Track proportion of bright white core vs dark border (to distinguish ws and ro/ws)
    total_all = len(v)
    fg = ~((v > 224) & (s < 24))
    white_frac = 1.0 - (np.count_nonzero(fg) / max(1, total_all))
    if np.count_nonzero(fg) < 6:
        return "ws", "Белый", [VAG_COLOR_META["ws"][1]]

    h, s, v = h[fg], s[fg], v[fg]
    counts = collections.Counter()

    m_sw = ((v < 82) & (s < 110)) | (v < 52)
    counts["sw"] = int(np.count_nonzero(m_sw))
    rem = ~m_sw

    m_br = rem & (h >= 4) & (h <= 25) & (s >= 32) & (v >= 52) & (v <= 165)
    counts["br"] = int(np.count_nonzero(m_br))
    rem = rem & ~m_br

    m_ro = rem & ((h < 10) | (h >= 164)) & (s >= 58) & (v >= 80)
    counts["ro"] = int(np.count_nonzero(m_ro))
    rem = rem & ~m_ro

    m_ge = rem & (h >= 14) & (h <= 39) & (s >= 55) & (v >= 140)
    counts["ge"] = int(np.count_nonzero(m_ge))
    rem = rem & ~m_ge

    m_gn = rem & (h > 39) & (h <= 85) & (s >= 45) & (v >= 65)
    counts["gn"] = int(np.count_nonzero(m_gn))
    rem = rem & ~m_gn

    m_bl = rem & (h > 85) & (h <= 132) & (s >= 45) & (v >= 65)
    counts["bl"] = int(np.count_nonzero(m_bl))
    rem = rem & ~m_bl

    m_li = rem & (h > 132) & (h < 164) & (s >= 35) & (v >= 65)
    counts["li"] = int(np.count_nonzero(m_li))
    rem = rem & ~m_li

    m_gr = rem & (s < 48) & (v >= 82) & (v <= 190)
    counts["gr"] = int(np.count_nonzero(m_gr))

    total = sum(counts.values())
    if total == 0:
        return "ws", "Белый", [VAG_COLOR_META["ws"][1]]

    ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    chrom = [(c, n) for c, n in ranked if c not in ("sw", "gr") and n / total >= 0.16]

    if chrom:
        c1, n1 = chrom[0]
        # Check for white-striped chromatic wire (e.g. ro/ws, gn/ws, bl/ws)
        c2 = None
        for c, n in ranked:
            if c == c1 or c == "gr":
                continue
            thresh = 0.28 if c == "sw" else 0.18
            if n / total >= thresh:
                if {c1, c} in ({"ro", "br"}, {"ge", "br"}):
                    continue
                c2 = c
                break
        if c2 is None and white_frac >= 0.42 and (n1 / total) >= 0.35 and counts["sw"] / total < 0.35:
            c2 = "ws"
        if c2:
            code = f"{c1}/{c2}"
            ru = f"{VAG_COLOR_META[c1][0]}/{VAG_COLOR_META[c2][0].lower()}"
            return code, ru, [VAG_COLOR_META[c1][1], VAG_COLOR_META[c2][1]]
        return c1, VAG_COLOR_META[c1][0], [VAG_COLOR_META[c1][1]]

    # Achromatic wire: sw vs gr vs ws
    if white_frac >= 0.50 and counts["sw"] / total < 0.55:
        return "ws", "Белый", [VAG_COLOR_META["ws"][1]]
    if counts["sw"] / total >= 0.35:
        return "sw", "Чёрный", [VAG_COLOR_META["sw"][1]]
    return "gr", "Серый", [VAG_COLOR_META["gr"][1]]


def build_wire_masks(img_bgr: np.ndarray, y_fb: int, y_ground: int, items: list[dict]):
    """Build half-res orthogonal wire mask using min-V / max-S pooling to preserve thin wire outlines."""
    H, W = img_bgr.shape[:2]
    H2, W2 = (H // 2) * 2, (W // 2) * 2
    hs, ws = H2 // 2, W2 // 2

    cropped = img_bgr[:H2, :W2]
    small = cv2.resize(cropped, (ws, hs), interpolation=cv2.INTER_AREA)

    # Full-res ink mask before 2x2 max-pooling so 1px black wire outlines NEVER disappear
    hsv_full = cv2.cvtColor(cropped, cv2.COLOR_BGR2HSV)
    s_full, v_full = hsv_full[:, :, 1], hsv_full[:, :, 2]
    ink_full = ((v_full < 142) | ((s_full > 58) & (v_full < 228))).astype(np.uint8)
    # 2x2 max-pool into half-res
    ink = (ink_full.reshape(hs, 2, ws, 2).max(axis=(1, 3)) * 255).astype(np.uint8)

    y_top = max(0, (y_fb // 2) + 2)
    y_bot = min(hs, (y_ground // 2) - 4)
    ink[:y_top, :] = 0
    ink[y_bot:, :] = 0
    ink[:, :40] = 0
    ink[:, ws - 40:] = 0

    # Build item-ownership grid & erase component interiors from ink
    owner = np.full((hs, ws), -1, dtype=np.int32)
    for idx, it in enumerate(items):
        if it.get("type") not in CONNECTABLE_TYPES:
            continue
        t = it.get("type")
        x0 = max(0, it["x"] // 2)
        y0 = max(0, it["y"] // 2)
        x1 = min(ws, (it["x"] + it["w"] + 1) // 2)
        y1 = min(hs, (it["y"] + it["h"] + 1) // 2)

        # Slightly expand owner capture zone for fusebox_pins (wire sits right under/beside pin label)
        if t == "fusebox_pin":
            ox0 = max(0, x0 - 6)
            ox1 = min(ws, x1 + 4)
            oy0 = max(0, y0 - 4)
            oy1 = min(hs, y1 + 4)
            owner[oy0:oy1, ox0:ox1] = idx
            # Erase only text area of fusebox_pin, keep wire below y1
            ink[y0:min(hs, y1), x0:x1] = 0
        else:
            owner[y0:y1, x0:x1] = idx
            if x1 - x0 > 6 and y1 - y0 > 6:
                ink[y0 + 2:y1 - 2, x0 + 2:x1 - 2] = 0

    # Fill white interior between the 2 black borders of white/striped wires (axis-specific!)
    v_filled = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 1)))
    h_filled = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 5)))

    # Keep only orthogonal runs (length >= 9 half-px = 18 full-px -> removes text & arrows)
    wire_v = cv2.morphologyEx(v_filled, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 9)))
    wire_h = cv2.morphologyEx(h_filled, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 1)))

    # Bridge short label/stripe gaps along each axis
    wire_v = cv2.morphologyEx(wire_v, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 8)))
    wire_h = cv2.morphologyEx(wire_h, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (8, 1)))

    wire_mask = cv2.bitwise_or(wire_v, wire_h)

    # Re-clear non-pin box interiors so wires don't cut through components
    for idx, it in enumerate(items):
        if it.get("type") not in CONNECTABLE_TYPES or it.get("type") == "fusebox_pin":
            continue
        x0 = max(0, it["x"] // 2)
        y0 = max(0, it["y"] // 2)
        x1 = min(ws, (it["x"] + it["w"] + 1) // 2)
        y1 = min(hs, (it["y"] + it["h"] + 1) // 2)
        if x1 - x0 > 6 and y1 - y0 > 6:
            wire_mask[y0 + 2:y1 - 2, x0 + 2:x1 - 2] = 0

    return small, wire_mask, owner, y_top, y_bot


def find_box_ports(wire_mask: np.ndarray, owner: np.ndarray, idx: int, it: dict) -> list[tuple[int, int, int]]:
    """Find exit points along borders of a hitbox, probing past small connector forks (4..14 half-px)."""
    hs, ws = wire_mask.shape
    x0 = max(1, it["x"] // 2)
    y0 = max(1, it["y"] // 2)
    x1 = min(ws - 2, (it["x"] + it["w"] + 1) // 2)
    y1 = min(hs - 2, (it["y"] + it["h"] + 1) // 2)
    t = it.get("type")
    ports = []

    def scan_horiz(sx0, sx1, y_offsets, dir_idx):
        seen_x = []
        for y_off in y_offsets:
            yp = y_off
            if not (2 <= yp < hs - 2):
                continue
            # Ensure no OTHER component sits right on this probe line
            row_w = wire_mask[yp, sx0:sx1] > 0
            row_o = owner[yp, sx0:sx1]
            valid = row_w & ((row_o == -1) | (row_o == idx))
            in_seg = False
            seg_start = 0
            for i, val in enumerate(valid):
                if val and not in_seg:
                    in_seg = True
                    seg_start = i
                elif not val and in_seg:
                    in_seg = False
                    cx = sx0 + (seg_start + i - 1) // 2
                    if all(abs(cx - px) > 7 for px in seen_x):
                        seen_x.append(cx)
                        ports.append((cx, yp, dir_idx))
            if in_seg:
                cx = sx0 + (seg_start + len(valid) - 1) // 2
                if all(abs(cx - px) > 7 for px in seen_x):
                    seen_x.append(cx)
                    ports.append((cx, yp, dir_idx))

    def scan_vert(sy0, sy1, x_offsets, dir_idx):
        seen_y = []
        for x_off in x_offsets:
            xp = x_off
            if not (2 <= xp < ws - 2):
                continue
            col_w = wire_mask[sy0:sy1, xp] > 0
            col_o = owner[sy0:sy1, xp]
            valid = col_w & ((col_o == -1) | (col_o == idx))
            in_seg = False
            seg_start = 0
            for i, val in enumerate(valid):
                if val and not in_seg:
                    in_seg = True
                    seg_start = i
                elif not val and in_seg:
                    in_seg = False
                    cy = sy0 + (seg_start + i - 1) // 2
                    if all(abs(cy - py) > 7 for py in seen_y):
                        seen_y.append(cy)
                        ports.append((xp, cy, dir_idx))
            if in_seg:
                cy = sy0 + (seg_start + len(valid) - 1) // 2
                if all(abs(cy - py) > 7 for py in seen_y):
                    seen_y.append(cy)
                    ports.append((xp, cy, dir_idx))

    if t == "fusebox_pin":
        # A single fusebox pin exits via ONE wire closest to its pin slot (never grab neighbor pins' wires!)
        scan_horiz(max(2, x0 - 10), min(ws - 2, x1 + 4), [y1 + 4, y1 + 9, y1 + 14], 2)
        if len(ports) > 1:
            # Prefer port closest to the left-center of the pin box (where the black pin fork sits)
            anchor_x = x0 + (x1 - x0) * 0.35
            ports.sort(key=lambda p: abs(p[0] - anchor_x))
            ports = [ports[0]]
    elif t == "ground":
        scan_horiz(max(2, x0 - 4), min(ws - 2, x1 + 4), [y0 - 4, y0 - 9], 0)
    else:
        scan_horiz(max(2, x0 - 3), min(ws - 2, x1 + 3), [y0 - 4, y0 - 9, y0 - 14], 0)
        scan_horiz(max(2, x0 - 3), min(ws - 2, x1 + 3), [y1 + 4, y1 + 9, y1 + 14], 2)
        scan_vert(max(2, y0 - 3), min(hs - 2, y1 + 3), [x0 - 4, x0 - 9], 3)
        scan_vert(max(2, y0 - 3), min(hs - 2, y1 + 3), [x1 + 4, x1 + 9], 1)

    return ports


def color_signature(small_bgr: np.ndarray, x: int, y: int, dx: int, dy: int, length: int = 8) -> np.ndarray:
    hs, ws = small_bgr.shape[:2]
    pts = []
    for k in range(2, length + 2):
        px, py = x + dx * k, y + dy * k
        if 1 <= px < ws - 1 and 1 <= py < hs - 1:
            patch = small_bgr[py - 1:py + 2, px - 1:px + 2].reshape(-1, 3)
            lum = patch.mean(axis=1)
            sel = patch[lum < 215]
            if len(sel) > 0:
                pts.append(sel)
    if not pts:
        return np.array([140.0, 140.0, 140.0])
    return np.vstack(pts).mean(axis=0)


def trace_from_port(
    small_bgr: np.ndarray,
    wire_mask: np.ndarray,
    owner: np.ndarray,
    start_idx: int,
    px: int,
    py: int,
    init_dir: int,
) -> list[tuple[int, list[tuple[int, int]]]]:
    hs, ws = wire_mask.shape
    results = []
    queue = collections.deque([(px, py, init_dir, [(px, py)], 0)])
    visited_cells = set()

    def has_wire(cx, cy):
        if not (2 <= cx < ws - 2 and 2 <= cy < hs - 2):
            return False
        return bool(np.any(wire_mask[cy - 2:cy + 3, cx - 2:cx + 3] > 0))

    def check_owner(cx, cy, radius=3):
        if not (radius <= cx < ws - radius and radius <= cy < hs - radius):
            return -1
        sub = owner[cy - radius:cy + radius + 1, cx - radius:cx + radius + 1]
        ys, xs = np.where((sub >= 0) & (sub != start_idx))
        if len(ys) == 0:
            return -1
        d2 = (ys - radius) ** 2 + (xs - radius) ** 2
        best = int(np.argmin(d2))
        return int(sub[ys[best], xs[best]])

    step = 4
    max_branches = 16
    branches_spawned = 0

    while queue:
        cx, cy, d, poly, turns = queue.popleft()
        dx, dy = DIRS[d]
        steps_taken = 0
        prev_cell = None

        while steps_taken < 320:
            nx, ny = cx + dx * step, cy + dy * step
            if not (3 <= nx < ws - 3 and 3 <= ny < hs - 3):
                break

            cell_key = (nx // 4, ny // 4, d)
            if cell_key != prev_cell:
                if cell_key in visited_cells:
                    break
                visited_cells.add(cell_key)
                prev_cell = cell_key

            hit = check_owner(nx, ny, radius=3)
            if hit >= 0:
                results.append((hit, poly + [(nx, ny)]))
                break

            # Keep centered on the wire axis
            if has_wire(nx, ny):
                if dy != 0:
                    row = wire_mask[ny, max(0, nx - 3):min(ws, nx + 4)]
                    nz = np.flatnonzero(row)
                    if len(nz):
                        nx = max(0, nx - 3) + int(nz.mean())
                else:
                    col = wire_mask[max(0, ny - 3):min(hs, ny + 4), nx]
                    nz = np.flatnonzero(col)
                    if len(nz):
                        ny = max(0, ny - 3) + int(nz.mean())

            # Check immediate hit ahead (crosses small connector fork up to 14 half-px!)
            found_near = False
            for look in (5, 9, 13):
                ha = check_owner(nx + dx * look, ny + dy * look, radius=2)
                if ha >= 0:
                    # Only snap across a fork if wire isn't clearly continuing elsewhere
                    if look <= 5 or not has_wire(nx + dx * look, ny + dy * look):
                        results.append((ha, poly + [(nx + dx * look, ny + dy * look)]))
                        found_near = True
                        break
            if found_near:
                break

            straight_ok = has_wire(nx + dx * 3, ny + dy * 3)
            left_d = (d - 1) % 4
            right_d = (d + 1) % 4
            ldx, ldy = DIRS[left_d]
            rdx, rdy = DIRS[right_d]
            left_ok = has_wire(nx + ldx * 6, ny + ldy * 6) and has_wire(nx + ldx * 11, ny + ldy * 11)
            right_ok = has_wire(nx + rdx * 6, ny + rdy * 6) and has_wire(nx + rdx * 11, ny + rdy * 11)

            if straight_ok:
                if (left_ok or right_ok) and turns < 5 and branches_spawned < max_branches:
                    sig_in = color_signature(small_bgr, nx, ny, -dx, -dy, 8)
                    sig_st = color_signature(small_bgr, nx, ny, dx, dy, 8)
                    dist_st = float(np.linalg.norm(sig_in - sig_st))
                    is_4way = left_ok and right_ok
                    for td, tdx, tdy, ok in ((left_d, ldx, ldy, left_ok), (right_d, rdx, rdy, right_ok)):
                        if not ok:
                            continue
                        sig_t = color_signature(small_bgr, nx, ny, tdx, tdy, 8)
                        dist_t = float(np.linalg.norm(sig_in - sig_t))
                        if is_4way:
                            if dist_t < 24 and dist_t <= dist_st + 10:
                                branches_spawned += 1
                                queue.append((nx + tdx * 5, ny + tdy * 5, td, poly + [(nx, ny)], turns + 1))
                        else:
                            if dist_t < 46:
                                branches_spawned += 1
                                queue.append((nx + tdx * 5, ny + tdy * 5, td, poly + [(nx, ny)], turns + 1))
                cx, cy = nx, ny
                steps_taken += 1
                continue

            # Straight ended: try jumping a short crossing/label gap
            jumped = False
            for g in (6, 10, 14):
                jx, jy = nx + dx * g, ny + dy * g
                h_j = check_owner(jx, jy, radius=3)
                if h_j >= 0:
                    results.append((h_j, poly + [(jx, jy)]))
                    jumped = True
                    break
                if has_wire(jx, jy) and has_wire(jx + dx * 4, jy + dy * 4):
                    cx, cy = jx, jy
                    steps_taken += 2
                    jumped = True
                    break
            if jumped:
                if results and results[-1][1][-1] == (jx, jy):
                    break
                continue

            # L-corner or T-end turn: verify color continuity so wire never turns onto a different-color bus!
            if turns < 6 and (left_ok or right_ok):
                sig_in = color_signature(small_bgr, nx, ny, -dx, -dy, 9)
                turned = False
                for td, tdx, tdy, ok in ((left_d, ldx, ldy, left_ok), (right_d, rdx, rdy, right_ok)):
                    if not ok or branches_spawned >= max_branches:
                        continue
                    sig_t = color_signature(small_bgr, nx, ny, tdx, tdy, 9)
                    if float(np.linalg.norm(sig_in - sig_t)) < 48:
                        branches_spawned += 1
                        queue.append((nx + tdx * 4, ny + tdy * 4, td, poly + [(nx, ny)], turns + 1))
                        turned = True
                if not turned:
                    # Color changed abruptly (likely hit an unboxed switch/sensor symbol): snap to nearest label
                    snap = check_owner(nx, ny, radius=10)
                    if snap >= 0:
                        results.append((snap, poly + [(nx, ny)]))
            else:
                # Wire terminated cleanly without turning (e.g. small unboxed sensor symbol next to label)
                snap = check_owner(nx, ny, radius=10)
                if snap >= 0:
                    results.append((snap, poly + [(nx, ny)]))
            break

    return results


def simplify_polyline(pts_full: list[list[int]]) -> list[list[int]]:
    if len(pts_full) <= 2:
        return pts_full
    out = [pts_full[0]]
    for i in range(1, len(pts_full) - 1):
        ax, ay = out[-1]
        bx, by = pts_full[i]
        cx, cy = pts_full[i + 1]
        if abs(bx - ax) < 4 and abs(by - ay) < 4:
            continue
        same_x = abs(ax - bx) <= 8 and abs(bx - cx) <= 8
        same_y = abs(ay - by) <= 8 and abs(by - cy) <= 8
        if not (same_x or same_y):
            out.append([bx, by])
    out.append(pts_full[-1])
    return out


def sample_wire_bgr(img_bgr: np.ndarray, pts_full: list[list[int]]) -> np.ndarray:
    H, W = img_bgr.shape[:2]
    samples = []
    for i in range(len(pts_full) - 1):
        x0, y0 = pts_full[i]
        x1, y1 = pts_full[i + 1]
        dist = int(math.hypot(x1 - x0, y1 - y0))
        if dist < 4:
            continue
        n = min(dist, 120)
        xs = np.linspace(x0, x1, n).astype(np.int32)
        ys = np.linspace(y0, y1, n).astype(np.int32)
        for px, py in zip(xs, ys):
            if 3 <= px < W - 3 and 3 <= py < H - 3:
                samples.append(img_bgr[py - 2:py + 3, px - 2:px + 3].reshape(-1, 3))
    if not samples:
        return np.zeros((0, 3), dtype=np.uint8)
    return np.vstack(samples)


def trace_page(pdf_page: int, items: list[dict], track_info: dict) -> tuple[int, list[dict]]:
    img_path = os.path.join(UPRIGHT_DIR, f"page_{pdf_page:02d}.jpg")
    img_bgr = cv2.imread(img_path)
    if img_bgr is None:
        return pdf_page, []

    H, W = img_bgr.shape[:2]
    pin_ys = [it["y"] for it in items if it.get("type") == "fusebox_pin"]
    y_fb = int(np.median(pin_ys)) - 6 if pin_ys else int(H * 0.22)
    y_ground = int(track_info.get("y_ground", int(H * 0.87))) if track_info else int(H * 0.87)

    small, wire_mask, owner, y_top, y_bot = build_wire_masks(img_bgr, y_fb, y_ground, items)

    best_edges = {}

    for idx, it in enumerate(items):
        if it.get("type") not in CONNECTABLE_TYPES:
            continue
        ports = find_box_ports(wire_mask, owner, idx, it)
        for px, py, d in ports:
            hits = trace_from_port(small, wire_mask, owner, idx, px, py, d)
            for target_idx, poly_half in hits:
                if target_idx == idx:
                    continue
                t_a, t_b = items[idx].get("type"), items[target_idx].get("type")
                if t_a == "ground" and t_b == "ground":
                    continue
                if t_a == "fusebox_pin" and t_b == "fusebox_pin":
                    ys = [p[1] for p in poly_half]
                    if max(ys) - y_top < 20:
                        continue
                pair = (min(idx, target_idx), max(idx, target_idx))
                pts_full = [[int(p[0] * 2), int(p[1] * 2)] for p in poly_half]
                if idx > target_idx:
                    pts_full.reverse()
                length = sum(
                    math.hypot(pts_full[i + 1][0] - pts_full[i][0], pts_full[i + 1][1] - pts_full[i][1])
                    for i in range(len(pts_full) - 1)
                )
                if length < 12 or length > 2600:
                    continue
                if pair not in best_edges or length < best_edges[pair][0]:
                    best_edges[pair] = (length, pts_full)

    wires = []
    for w_idx, ((i_a, i_b), (_, pts_full)) in enumerate(sorted(best_edges.items())):
        a, b = items[i_a], items[i_b]
        simp = simplify_polyline(pts_full)
        # Verify color consistency along multi-segment wires (prevents jumping onto another color bus)
        if len(simp) >= 3:
            seg_first = sample_wire_bgr(img_bgr, simp[:2])
            seg_last = sample_wire_bgr(img_bgr, simp[-2:])
            if len(seg_first) >= 16 and len(seg_last) >= 16:
                c_first, _, _ = classify_pixels_vag(seg_first)
                c_last, _, _ = classify_pixels_vag(seg_last)
                set_f = set(c_first.split("/"))
                set_l = set(c_last.split("/"))
                # Reject if start and end segments have zero overlapping VAG colors (unless gr/sw/ws noise)
                if not (set_f & set_l) and not (set_f <= {"sw", "gr", "ws"} and set_l <= {"sw", "gr", "ws"}):
                    continue
        bgr_sample = sample_wire_bgr(img_bgr, simp)
        color_code, color_ru, color_hex = classify_pixels_vag(bgr_sample)
        wires.append({
            "id": f"w{pdf_page}_{w_idx}",
            "from_id": a["id"],
            "from_code": a["code"],
            "from_type": a["type"],
            "to_id": b["id"],
            "to_code": b["code"],
            "to_type": b["type"],
            "color": color_code,
            "color_ru": color_ru,
            "color_hex": color_hex,
            "points": simp,
            "verified": False,
        })

    return pdf_page, wires


def render_debug_wires(pdf_page: int, items: list[dict], wires: list[dict], out_path: str):
    img = cv2.imread(os.path.join(UPRIGHT_DIR, f"page_{pdf_page:02d}.jpg"))
    if img is None:
        return
    overlay = img.copy()

    def hex_to_bgr(hx: str):
        hx = hx.lstrip("#")
        return (int(hx[4:6], 16), int(hx[2:4], 16), int(hx[0:2], 16))

    for w in wires:
        pts = np.array(w["points"], dtype=np.int32)
        if len(pts) < 2:
            continue
        bgr = hex_to_bgr(w["color_hex"][0])
        cv2.polylines(overlay, [pts], False, (255, 255, 255), 8, cv2.LINE_AA)
        cv2.polylines(overlay, [pts], False, bgr, 4, cv2.LINE_AA)
        mid = pts[len(pts) // 2]
        cv2.putText(
            overlay, w["color"], (int(mid[0]) + 4, int(mid[1]) - 4),
            cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 3, cv2.LINE_AA,
        )
        cv2.putText(
            overlay, w["color"], (int(mid[0]) + 4, int(mid[1]) - 4),
            cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA,
        )

    for it in items:
        if it["type"] == "track_ref":
            cv2.rectangle(overlay, (it["x"], it["y"]), (it["x"] + it["w"], it["y"] + it["h"]), (160, 110, 0), 2)
            lbl = f"[{it['code']}]->p{it.get('target_page') or '?'}"
            cv2.putText(overlay, lbl, (it["x"], max(14, it["y"] - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (160, 110, 0), 1, cv2.LINE_AA)

    blended = cv2.addWeighted(overlay, 0.80, img, 0.20, 0)
    cv2.imwrite(out_path, blended, [int(cv2.IMWRITE_JPEG_QUALITY), 85])


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--pages", type=str, default="", help="Comma-separated PDF page numbers (default: all 19..59)")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--debug-dir", type=str, default="")
    args = parser.parse_args()

    hb = json.load(open(os.path.join(DATA_DIR, "hitboxes.json"), encoding="utf-8"))
    tr = json.load(open(os.path.join(DATA_DIR, "tracks.json"), encoding="utf-8"))

    if args.pages:
        pages = [int(p.strip()) for p in args.pages.split(",") if p.strip()]
    else:
        pages = sorted(int(k) for k in hb.keys())

    t0 = time.time()
    out_wires = {}
    if os.path.exists(os.path.join(DATA_DIR, "wires.json")) and args.pages:
        out_wires = json.load(open(os.path.join(DATA_DIR, "wires.json"), encoding="utf-8"))

    with ProcessPoolExecutor(max_workers=min(args.workers, len(pages))) as ex:
        futs = {
            ex.submit(trace_page, p, hb[str(p)]["items"], tr.get(str(p), {})): p
            for p in pages
        }
        for fut in as_completed(futs):
            p, wires = fut.result()
            out_wires[str(p)] = wires
            if args.debug_dir:
                os.makedirs(args.debug_dir, exist_ok=True)
                render_debug_wires(p, hb[str(p)]["items"], wires, os.path.join(args.debug_dir, f"debug_wires_p{p}.jpg"))

    ordered = {str(k): out_wires[str(k)] for k in sorted(int(x) for x in out_wires.keys())}
    out_path = os.path.join(DATA_DIR, "wires.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(ordered, f, ensure_ascii=False, indent=2)

    total = sum(len(v) for v in ordered.values())
    counts = [len(v) for v in ordered.values()]
    print(
        f"Traced {total} wires across {len(ordered)} pages in {time.time() - t0:.1f}s "
        f"(min={min(counts)}, max={max(counts)}, avg={total / max(1, len(counts)):.1f}/page)"
    )


if __name__ == "__main__":
    main()
