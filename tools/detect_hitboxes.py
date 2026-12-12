"""High-accuracy automatic hitbox detector for upright VW Golf II / Jetta II wiring diagrams.

Detects:
- Component codes (A..Z, E1..E109, F1..F93, G1..G114, J2..J243, K1..K48, L1..L66, M1..M19,
  N1..N113, T1..T32 with pin suffixes like T28/16, T2a/1, T5e/4, V2..V59, W3..W15, Z1..Z21, etc.)
- Fuses in the grey fusebox strip (S1..S22 or bare S + amperage)
- Fusebox pin connectors along the bottom edge of the fusebox (CE1: A16, C18, D24, L1, P...;
  CE2: A1/5, G2/11, H1/4, U2/12, W/3, Z1...)
- Ground points in circles right above the bottom ground bar ((1), (2), (10), (15), (82), (119)...)
- Plus-connection nodes in circles inside the diagram ((C3), (X1), (A11), (E1), (G3), (Q1)...)
- Main DIN power rails at the top of the fusebox (30, 15, X, 31, 50) as terminals
- Smart hitbox expansion onto colored component boxes (cyan boxes, red motor circles,
  small yellow bulb circles, yellow fuse bars) while preserving label_box and never merging
  huge yellow instrument cluster panels.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_IMG_DIR = os.path.join(ROOT, "assets", "pdf_upright")
DEFAULT_LEGEND = os.path.join(ROOT, "data", "legend_dict.json")
DEFAULT_TOC = os.path.join(ROOT, "data", "toc.json")
DEFAULT_OUT = os.path.join(ROOT, "data", "hitboxes.json")

# Cyrillic / Greek / punctuation homoglyph map -> ASCII Latin
HOMOGLYPHS = str.maketrans({
    "А": "A", "В": "B", "С": "C", "Е": "E", "Н": "H", "К": "K",
    "М": "M", "О": "O", "Р": "P", "Т": "T", "Х": "X", "У": "Y",
    "З": "3", "Б": "E",
    "а": "a", "в": "b", "с": "c", "е": "e", "н": "h", "к": "k",
    "м": "m", "о": "o", "р": "p", "т": "t", "х": "x", "у": "y",
    "｜": "/", "|": "/", "\\": "/", "／": "/", "：": ":", "（": "(", "）": ")",
})

# Standard VW Golf II / Jetta II component single-letter codes
SINGLE_LETTER_COMPONENTS = {
    "A", "B", "C", "D", "F", "G", "H", "N", "O", "P", "Q", "R", "T", "U", "V", "W", "X",
}

# Known valid component prefixes & number ranges (fallback when legend_dict.json is absent)
COMP_NUM_RANGES: Dict[str, Tuple[int, int]] = {
    "C": (1, 5),
    "D": (50, 55),
    "E": (1, 140),
    "F": (1, 120),
    "G": (1, 140),
    "H": (1, 15),
    "J": (1, 260),
    "K": (1, 60),
    "L": (1, 80),
    "M": (1, 30),
    "N": (1, 140),
    "R": (1, 20),
    "S": (23, 55),  # external inline/thermal fuses like S24, S27, S37
    "U": (1, 10),
    "V": (1, 80),
    "W": (1, 30),
    "Y": (1, 6),
    "Z": (1, 30),
}

# Valid T-connector pin counts in VW Golf II / Jetta II
VALID_T_SIZES = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 18, 20, 24, 25, 28, 32}

# Known plus-connection node codes (inside circles in main wiring area)
DEFAULT_PLUS_NODES = {
    "A1", "A2", "A3", "A4", "A11", "A15", "A20", "A21", "A32", "A40",
    "B1", "B2", "B10", "B15", "B135", "B149", "B163", "B165",
    "C1", "C2", "C3", "C4", "C10",
    "D1", "D2", "D3", "D50", "D52",
    "E1", "E2", "E3", "E7", "E8",
    "G1", "G2", "G3", "G4",
    "L1", "L2",
    "N1", "P1", "Q1", "Q2", "R1", "U1", "V1", "W1", "X1", "X2", "Z1",
}

# CE2 fusebox plug names (prefix before /pin)
CE2_PLUGS = {
    "A1", "A2", "B", "C", "D", "E", "F", "G1", "G2", "H1", "H2",
    "J", "K", "L", "M", "N", "P", "Q", "R", "S", "T", "U1", "U2", "V", "W", "X", "Y", "Z1", "Z2",
}
CE2_STANDALONE_PINS = {"30", "30B", "Z1", "Z2", "T1", "P", "N", "G1", "G2", "TV4", "TV5", "TV6", "TV8", "TV13"}

# CE1 fusebox plug ranges
CE1_PLUG_RANGES: Dict[str, Tuple[int, int]] = {
    "A": (1, 28),
    "B": (1, 28),
    "C": (1, 22),
    "D": (1, 29),
    "E": (1, 18),
    "G": (1, 10),
    "H": (1, 6),
    "K": (1, 6),
    "L": (1, 4),
    "M": (1, 4),
}
CE1_STANDALONE_PINS = {"N", "P", "M", "30", "30B"}

# Typical relay / terminal noise tokens to never misclassify as components
NOISE_TOKENS = {
    "HB", "RF", "BL", "BR", "SW", "RO", "RT", "GN", "GE", "WS", "GR", "LI", "VI", "OR",
    "II", "III", "IV", "OK", "ON", "OFF", "IN", "OUT", "NO", "NC",
    "58B", "49A", "15A", "10A", "20A", "30A", "25A", "5A",
    "5SAS", "9SAS", "BG",
}

# Common known VW Golf II relay numbers (helps resolve OCR confusions like J50 -> J59)
KNOWN_RELAYS = {
    "J2", "J4", "J5", "J6", "J9", "J12", "J13", "J14", "J16", "J17", "J18", "J21",
    "J29", "J30", "J31", "J32", "J33", "J39", "J44", "J52", "J53", "J59", "J60",
    "J68", "J80", "J81", "J88", "J98", "J99", "J101", "J102", "J104", "J114", "J115",
    "J120", "J126", "J130", "J131", "J138", "J140", "J142", "J151", "J154", "J159",
    "J162", "J169", "J176", "J179", "J192", "J197", "J213", "J220", "J243",
}


@dataclass
class DictionaryBundle:
    components: Set[str] = field(default_factory=set)
    fuses: Set[str] = field(default_factory=set)
    grounds: Set[str] = field(default_factory=set)
    plus_nodes: Set[str] = field(default_factory=set)
    ce1_plugs: Set[str] = field(default_factory=set)
    ce2_plugs: Set[str] = field(default_factory=set)
    terminals: Set[str] = field(default_factory=set)
    has_external_legend: bool = False
    page_generation: Dict[int, str] = field(default_factory=dict)


def load_dictionaries(legend_path: str, toc_path: str) -> DictionaryBundle:
    bundle = DictionaryBundle()
    bundle.plus_nodes.update(DEFAULT_PLUS_NODES)
    bundle.terminals.update({"30", "15", "X", "31", "50"})
    bundle.ce1_plugs.update(CE1_PLUG_RANGES.keys())
    bundle.ce2_plugs.update(CE2_PLUGS)

    if legend_path and os.path.exists(legend_path):
        try:
            with open(legend_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            bundle.has_external_legend = True
            if isinstance(data, dict):
                if isinstance(data.get("components"), dict):
                    bundle.components.update(str(c).strip() for c in data["components"].keys())
                # Extra valid diagram codes not always in main legend (e.g. D50 diode connection)
                bundle.components.add("D50")
                if isinstance(data.get("grounds"), dict):
                    bundle.grounds.update(str(c).strip().strip("()") for c in data["grounds"].keys())
                if isinstance(data.get("plus_nodes"), dict) and data["plus_nodes"]:
                    bundle.plus_nodes = {str(c).strip() for c in data["plus_nodes"].keys()}
                if isinstance(data.get("terminals"), dict):
                    bundle.terminals.update(str(c).strip().upper() for c in data["terminals"].keys())
                for fk in ("fuses", "fuses_ce1", "fuses_ce2"):
                    if isinstance(data.get(fk), dict):
                        bundle.fuses.update(str(c).strip() for c in data[fk].keys())
                if isinstance(data.get("fusebox_connectors_ce1"), dict):
                    bundle.ce1_plugs.update(str(c).strip() for c in data["fusebox_connectors_ce1"].keys())
                if isinstance(data.get("fusebox_connectors_ce2"), dict):
                    bundle.ce2_plugs.update(str(c).strip() for c in data["fusebox_connectors_ce2"].keys())
        except Exception as exc:
            print(f"[warn] Failed to load legend {legend_path}: {exc}", file=sys.stderr)

    if toc_path and os.path.exists(toc_path):
        try:
            with open(toc_path, "r", encoding="utf-8") as f:
                toc_data = json.load(f)
            if isinstance(toc_data, list):
                for entry in toc_data:
                    if isinstance(entry, dict) and "pdf_page" in entry:
                        bundle.page_generation[int(entry["pdf_page"])] = str(entry.get("generation", "")).upper()
        except Exception as exc:
            print(f"[warn] Failed to load toc {toc_path}: {exc}", file=sys.stderr)

    return bundle


@dataclass
class RawDetection:
    code: str
    raw: str
    type: str  # component, fuse, fusebox_pin, ground, plus_node, terminal
    x: float
    y: float
    w: float
    h: float
    confidence: float
    source: str
    extra_box: Optional[Tuple[int, int, int, int]] = None  # optional visual box from fuse/circle detector


@dataclass
class PageLayout:
    width: int
    height: int
    x_min: int
    x_max: int
    y_fb_left: int
    y_fb_right: int
    y_gnd_left: int
    y_gnd_right: int
    is_single_diagram: bool

    def y_fb(self, x: float) -> float:
        if self.is_single_diagram:
            return self.y_fb_left
        return self.y_fb_left if x < self.width * 0.5 else self.y_fb_right

    def y_gnd(self, x: float) -> float:
        if self.is_single_diagram:
            return self.y_gnd_left
        return self.y_gnd_left if x < self.width * 0.5 else self.y_gnd_right


def detect_layout(img: np.ndarray) -> PageLayout:
    H, W = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    b, g, r = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)

    # Detect left and right blue page margin strips
    blue_strip = ((b - r) > 45) & (b > 115)
    col_blue = blue_strip.mean(axis=0)
    x_min = int(0.045 * W)
    for x in range(0, int(0.085 * W)):
        if col_blue[x] > 0.35:
            x_min = max(x_min, x + 6)
    x_max = int(0.955 * W)
    for x in range(W - 1, int(0.915 * W), -1):
        if col_blue[x] > 0.35:
            x_max = min(x_max, x - 6)

    def find_fb_gnd(x0: int, x1: int) -> Tuple[Optional[int], float, Optional[int], float]:
        p75 = np.percentile(gray[:, x0:x1], 75, axis=1)
        win = max(12, int(0.015 * H))
        best_fb, best_fb_j = None, -1e9
        for y in range(int(0.14 * H), int(0.265 * H)):
            above = float(p75[y - win:y - 3].mean())
            below = float(p75[y + 3:y + win].mean())
            if below > 218 and above < below - 14:
                j = below - above
                if j > best_fb_j:
                    best_fb_j, best_fb = j, y
        best_g, best_g_j = None, -1e9
        for y in range(int(0.79 * H), int(0.905 * H)):
            above = float(p75[y - win:y - 4].mean())
            below = float(p75[y + 4:y + win].mean())
            if above > 215 and below < above - 11:
                j = above - below
                if j > best_g_j:
                    best_g_j, best_g = j, y
        return best_fb, best_fb_j, best_g, best_g_j

    fb_l, fbj_l, g_l, gj_l = find_fb_gnd(int(0.10 * W), int(0.45 * W))
    fb_r, fbj_r, g_r, gj_r = find_fb_gnd(int(0.55 * W), int(0.90 * W))
    fb_c, fbj_c, g_c, gj_c = find_fb_gnd(int(0.28 * W), int(0.72 * W))

    # Detect single-diagram pages (p20, p59) where either outer side lacks a fusebox or center spans continuously
    gutter_p75 = np.percentile(gray[int(0.07 * H):int(0.18 * H), int(0.48 * W):int(0.52 * W)], 75)
    is_single = (fb_l is None or fb_r is None or fbj_l < 16 or fbj_r < 16 or gutter_p75 < 218)

    if is_single and fb_c is not None and g_c is not None:
        return PageLayout(W, H, x_min, x_max, fb_c, fb_c, g_c, g_c, True)

    y_fb_l = fb_l if fb_l is not None else (fb_r if fb_r is not None else int(0.20 * H))
    y_fb_r = fb_r if fb_r is not None else y_fb_l
    y_g_l = g_l if g_l is not None else (g_r if g_r is not None else int(0.845 * H))
    y_g_r = g_r if g_r is not None else y_g_l
    return PageLayout(W, H, x_min, x_max, y_fb_l, y_fb_r, y_g_l, y_g_r, False)


def detect_visual_shapes(img: np.ndarray, layout: PageLayout) -> Dict[str, List[Tuple[int, int, int, int]]]:
    H, W = img.shape[:2]
    s = W / 2200.0
    b = img[:, :, 0].astype(np.int16)
    g = img[:, :, 1].astype(np.int16)
    r = img[:, :, 2].astype(np.int16)

    y_gnd_min = min(layout.y_gnd_left, layout.y_gnd_right)
    y_fb_max = max(layout.y_fb_left, layout.y_fb_right)

    active = np.zeros((H, W), dtype=bool)
    active[int(0.045 * H):int(y_gnd_min - 0.012 * H), layout.x_min:layout.x_max] = True

    # 1. Cyan component boxes (relays, switches, ECUs, sensors, motors, starter, alternator, etc.)
    cyan_raw = active & ((b - r) > 34) & ((g - r) > 8) & (b > 120)
    cyan_u8 = cyan_raw.astype(np.uint8) * 255
    k_open = max(5, int(round(6.5 * s)))
    cyan_clean = cv2.morphologyEx(cyan_u8, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (k_open, k_open)))
    # Very gentle close (3x3) to heal internal black symbols without merging adjacent separate boxes (N23/S24/V2)
    cyan_clean = cv2.morphologyEx(cyan_clean, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))

    cyan_boxes: List[Tuple[int, int, int, int]] = []
    num, _, stats, _ = cv2.connectedComponentsWithStats(cyan_clean)
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if w < int(20 * s) or h < int(20 * s):
            continue
        if w > int(340 * s) or h > int(260 * s):
            continue
        if area < int(320 * s * s):
            continue
        # Exclude tiny green-cyan cross-reference track number boxes ([70], [149], [170], [72], [30], [31], [44], [54])
        # Cross-ref boxes are ~22..44px wide x ~18..29px tall and outside the fusebox
        if w <= int(46 * s) and h <= int(31 * s) and y > layout.y_fb(x + w / 2):
            continue
        cyan_boxes.append((int(x), int(y), int(w), int(h)))

    # 2. Red motor circles (standalone or inside cyan boxes)
    red_raw = active & ((r - b) > 55) & ((r - g) > 45) & (r > 135)
    red_u8 = red_raw.astype(np.uint8) * 255
    red_clean = cv2.morphologyEx(red_u8, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_open, k_open)))
    red_clean = cv2.morphologyEx(red_clean, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    red_circles: List[Tuple[int, int, int, int]] = []
    num, _, stats, _ = cv2.connectedComponentsWithStats(red_clean)
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if int(18 * s) <= w <= int(68 * s) and int(18 * s) <= h <= int(68 * s):
            if 0.65 <= (w / max(1, h)) <= 1.55 and area >= int(220 * s * s):
                red_circles.append((int(x), int(y), int(w), int(h)))

    # 3. Small yellow lamp/bulb circles (NEVER huge yellow instrument clusters!)
    yellow_raw = active & ((r - b) > 48) & ((g - b) > 38) & (r > 165) & (g > 155)
    yellow_u8 = yellow_raw.astype(np.uint8) * 255

    yellow_bulbs: List[Tuple[int, int, int, int]] = []
    yb_mask = yellow_u8.copy()
    yb_mask[:int(y_fb_max + 0.02 * H), :] = 0
    yb_clean = cv2.morphologyEx(yb_mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (max(5, int(5 * s)), max(5, int(5 * s)))))
    num, _, stats, _ = cv2.connectedComponentsWithStats(yb_clean)
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if int(16 * s) <= w <= int(54 * s) and int(16 * s) <= h <= int(54 * s):
            if 0.68 <= (w / max(1, h)) <= 1.48 and area >= int(160 * s * s):
                yellow_bulbs.append((int(x), int(y), int(w), int(h)))

    # 4. Yellow vertical fuse bars inside grey fusebox (wider threshold for pale scans like p30)
    yellow_fuse_raw = active & ((r - b) > 26) & ((g - b) > 20) & (r > 150) & (g > 140)
    yf_mask = yellow_fuse_raw.astype(np.uint8) * 255
    yf_mask[int(y_fb_max - 0.008 * H):, :] = 0
    yf_mask[:int(0.065 * H), :] = 0
    yf_clean = cv2.morphologyEx(yf_mask, cv2.MORPH_OPEN, np.ones((max(3, int(4 * s)), max(2, int(3 * s))), np.uint8))
    yf_clean = cv2.morphologyEx(yf_clean, cv2.MORPH_CLOSE, np.ones((5, 3), np.uint8))
    fuse_bars: List[Tuple[int, int, int, int]] = []
    num, _, stats, _ = cv2.connectedComponentsWithStats(yf_clean)
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if y + h > layout.y_fb(x + w / 2) - int(4 * s):
            continue
        if int(6 * s) <= w <= int(34 * s) and int(20 * s) <= h <= int(90 * s) and h >= 1.25 * w:
            fuse_bars.append((int(x), int(y), int(w), int(h)))

    # 5. Huge yellow instrument cluster regions (to avoid expanding single labels to whole cluster)
    yellow_clusters: List[Tuple[int, int, int, int]] = []
    yc_clean = cv2.morphologyEx(yb_mask, cv2.MORPH_OPEN, np.ones((max(9, int(12 * s)), max(9, int(12 * s))), np.uint8))
    num, _, stats, _ = cv2.connectedComponentsWithStats(yc_clean)
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if w > int(160 * s) and h > int(70 * s):
            yellow_clusters.append((int(x), int(y), int(w), int(h)))

    return {
        "cyan_boxes": cyan_boxes,
        "red_circles": red_circles,
        "yellow_bulbs": yellow_bulbs,
        "fuse_bars": fuse_bars,
        "yellow_clusters": yellow_clusters,
    }


def make_prefix_suffix() -> Tuple[np.ndarray, np.ndarray]:
    prefix = np.full((48, 80, 3), 255, dtype=np.uint8)
    cv2.putText(prefix, "ID:", (6, 36), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2, cv2.LINE_AA)
    suffix = np.full((48, 24, 3), 255, dtype=np.uint8)
    return prefix, suffix


def strip_id_prefix(text: str) -> str:
    t = text.strip()
    t = re.sub(r"^[1I|l]?[DO0][:：;\.\-\s]+", "", t)
    t = re.sub(r"^ID[:：;\.\-\s]*", "", t, flags=re.IGNORECASE)
    return t.strip()


def batch_recognize_crops(
    ocr: RapidOCR,
    crops: List[np.ndarray],
    prefix: np.ndarray,
    suffix: np.ndarray,
    use_prefix: bool = True,
) -> List[Tuple[str, float]]:
    if not crops:
        return []
    prepared: List[np.ndarray] = []
    for crop in crops:
        ch, cw = crop.shape[:2]
        if ch <= 0 or cw <= 0:
            prepared.append(np.full((48, 120, 3), 255, dtype=np.uint8))
            continue
        new_w = max(18, int(round(cw * 36.0 / ch)))
        rs = cv2.resize(crop, (new_w, 36), interpolation=cv2.INTER_CUBIC)
        pad = cv2.copyMakeBorder(rs, 6, 6, 8, 8, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        if use_prefix:
            prepared.append(np.hstack([prefix, pad, suffix]))
        else:
            prepared.append(pad)
    rec_res, _ = ocr.text_recognizer(prepared)
    out: List[Tuple[str, float]] = []
    for txt, sc in rec_res:
        clean = strip_id_prefix(txt) if use_prefix else txt.strip()
        out.append((clean, float(sc)))
    return out


# ---------------- Normalization & Classification ----------------

def clean_raw_text(raw: str) -> str:
    t = raw.translate(HOMOGLYPHS)
    # Remove leading/trailing non-alphanumeric & CJK inline-connector artifacts (由, 申, 中, 回, etc.)
    t = re.sub(r"^[^A-Za-z0-9(/]+", "", t)
    t = re.sub(r"[^A-Za-z0-9)+/]+$", "", t)
    t = t.replace(" ", "")
    return t


def fix_digits(s: str) -> str:
    return (
        s.replace("O", "0").replace("o", "0").replace("D", "0")
        .replace("l", "1").replace("I", "1").replace("i", "1").replace("|", "1")
        .replace("S", "5").replace("s", "5")
        .replace("Z", "2").replace("z", "2")
        .replace("B", "8")
        .replace("g", "9").replace("q", "9")
        .replace("b", "6")
    )


def normalize_ground(raw: str, bundle: DictionaryBundle) -> Optional[str]:
    t = clean_raw_text(raw).strip("()")
    if not t:
        return None
    t_dig = fix_digits(t)
    m = re.search(r"\d{1,3}", t_dig)
    if not m:
        return None
    num_s = m.group(0).lstrip("0")
    if not num_s:
        return None
    val = int(num_s)
    if 1 <= val <= 299:
        if bundle.grounds:
            if str(val) in bundle.grounds:
                return str(val)
            # If 3-digit value has spurious leading/trailing digit from circle rim, check substring
            if len(num_s) == 3:
                for sub in (num_s[1:], num_s[:-1]):
                    sub_c = sub.lstrip("0")
                    if sub_c in bundle.grounds:
                        return sub_c
            # If 1-digit fragment like '7' (not in grounds!) came from clipped '17', reject fragment
            return None
        return str(val)
    return None


def normalize_plus_node(raw: str, bundle: DictionaryBundle) -> Optional[str]:
    t = clean_raw_text(raw).strip("()")
    if not t or len(t) > 5:
        return None
    head = t[0].upper()
    if head == "0":
        head = "D"
    elif head == "1":
        head = "I"
    tail = fix_digits(t[1:])
    if not head.isalpha() or not tail.isdigit():
        return None
    cand = f"{head}{int(tail)}"
    if cand in bundle.plus_nodes:
        return cand
    if not bundle.has_external_legend and head in {"A", "B", "C", "D", "E", "G", "L", "N", "P", "Q", "R", "U", "V", "W", "X", "Z"} and 1 <= int(tail) <= 99:
        return cand
    return None


def normalize_fuse(raw: str, bundle: DictionaryBundle) -> Optional[str]:
    t = clean_raw_text(raw)
    if not t:
        return None
    tu = t.upper()
    if tu in {"S", "$", "5"}:
        return "S"
    if tu == "STE":
        return "S18"
    if tu[0] in {"S", "5", "$"} and len(tu) >= 2:
        rest_d = fix_digits(t[1:])
        m = re.match(r"^(\d{1,2})", rest_d)
        if m:
            num = int(m.group(1))
            cand = f"S{num}"
            if 1 <= num <= 22 or cand in bundle.fuses:
                return cand
    return None


def normalize_fusebox_pin(raw: str, bundle: DictionaryBundle) -> Optional[str]:
    t = clean_raw_text(raw)
    if not t or len(t) > 7:
        return None
    tu = t.upper()
    if tu in NOISE_TOKENS:
        return None
    if tu in CE2_STANDALONE_PINS or tu in CE1_STANDALONE_PINS:
        return tu

    # CE2 slash format: A1/5, U2/12, G2/11, H1/4, F/5, R/10, W/3, Y/3, C/6, M/2, Q/2, D/1, K/12, P/3
    if "/" in tu:
        parts = tu.split("/")
        if len(parts) == 2 and parts[0] and parts[1]:
            p_left, p_right = parts[0], parts[1]
            if p_left[0] == "0":
                p_left = ("U" if len(p_left) == 2 and p_left[1] in "12" else "D") + p_left[1:]
            if len(p_left) == 2:
                p_left = p_left[0] + fix_digits(p_left[1])
            p_right_d = fix_digits(p_right)
            if p_left in bundle.ce2_plugs and p_right_d.isdigit() and 1 <= int(p_right_d) <= 16:
                return f"{p_left}/{int(p_right_d)}"
        return None

    # CE2 missing-slash repairs (e.g., U2112 -> U2/12, G2111 -> G2/11, H114 -> H1/4, A115 -> A1/5, 02112 -> U2/12)
    m_noslash = re.match(r"^([AUGH0][12])[1Il/](\d{1,2})$", tu)
    if m_noslash:
        plug = m_noslash.group(1)
        if plug.startswith("0"):
            plug = "U" + plug[1:]
        pin = int(m_noslash.group(2))
        if plug in bundle.ce2_plugs and 1 <= pin <= 16:
            return f"{plug}/{pin}"

    # CE1 format: A1..A28, B1..B28, C1..C22, D1..D29, E1..E18, G1..G10, H1..H6, K1..K6, L1..L4, M1..M4
    if len(tu) >= 2:
        head = tu[0]
        if head == "0":
            head = "D"
        elif head == "1":
            return None
        if head in CE1_PLUG_RANGES:
            rest_d = fix_digits(t[1:])
            if rest_d.isdigit():
                num = int(rest_d)
                lo, hi = CE1_PLUG_RANGES[head]
                if lo <= num <= hi:
                    return f"{head}{num}"

    return None


def normalize_t_connector(t: str) -> Optional[str]:
    """Normalize VW T-connector labels like T, T1, T1a, T2a/1, T5e/4, T28/16, T32/9, T329 -> T32/9."""
    if not t or t[0].upper() != "T":
        return None
    if t == "T":
        return "T"
    # Direct OCR fixes for common 1-pin inline connectors (Tit/Tif/Tlf -> T1f, Tla -> T1a, etc.)
    t_spec = {
        "Tit": "T1f", "Tif": "T1f", "Tlf": "T1f", "T1t": "T1f",
        "Tla": "T1a", "Tia": "T1a", "Tlb": "T1b", "Tib": "T1b",
        "Tlc": "T1c", "Tic": "T1c", "Tld": "T1d", "Tid": "T1d",
        "Tlm": "T1m", "Tim": "T1m", "Tln": "T1n", "Tin": "T1n",
    }
    if t in t_spec:
        return t_spec[t]
    body = t[1:]
    # Check exact standard format: T<num><opt_lower_letter></<pin>>
    m = re.fullmatch(r"([0-9lIiO]{1,2})([a-zA-Z]?)(?:/([0-9lIiOSszgBb]{1,2}[a-z]?))?", body)
    if m:
        sz_raw, sub_let, pin_raw = m.group(1), m.group(2), m.group(3)
        sz_d = fix_digits(sz_raw)
        if sz_d.isdigit():
            sz = int(sz_d)
            if sz in VALID_T_SIZES:
                sub = sub_let.lower() if sub_let else ""
                if pin_raw is not None:
                    pm = re.match(r"^([0-9lIiOSszgBb]{1,2})([a-z]?)$", pin_raw)
                    if pm:
                        pnum = int(fix_digits(pm.group(1)))
                        # Pin index CANNOT exceed connector pin count sz! (Kills false positives like T1/31 from 4/31!)
                        if 1 <= pnum <= sz:
                            return f"T{sz}{sub}/{pnum}"
                    return None
                return f"T{sz}{sub}"
    # Handle dropped slash in multi-pin connectors: T329 -> T32/9, T3219 -> T32/9, T2816 -> T28/16, T2a1 -> T2a/1, T5e4 -> T5e/4
    m2 = re.fullmatch(r"(32|28|24|20|18|16|14|12|10|8|7|6|5|4|3|2|1)([a-z])([1Il/]?)([0-9lIiO]{1,2})", body)
    if m2:
        sz = int(m2.group(1))
        sub = m2.group(2)
        pnum = int(fix_digits(m2.group(4)))
        if 1 <= pnum <= sz:
            return f"T{sz}{sub}/{pnum}"
    # T3219 -> T32/9, T329 -> T32/9, T2816 -> T28/16, T28116 -> T28/16, T88 -> T8/8, T64 -> T6/4
    m3 = re.fullmatch(r"(32|28|24|16|14|12|10|8|6|5|4|3|2)([0-9lIiO]{1,3})", body)
    if m3:
        sz = int(m3.group(1))
        tail = fix_digits(m3.group(2))
        if len(tail) >= 2 and tail[0] == "1":
            p_drop = int(tail[1:])
            p_full = int(tail)
            if 1 <= p_full <= sz and len(tail) == 2 and sz >= 16:
                if p_drop <= sz and (p_full > sz or tail == "19"):
                    return f"T{sz}/{p_drop}"
                return f"T{sz}/{p_full}"
            elif 1 <= p_drop <= sz:
                return f"T{sz}/{p_drop}"
        elif tail.isdigit():
            pnum = int(tail)
            if 1 <= pnum <= sz:
                return f"T{sz}/{pnum}"
    return None


def normalize_component(
    raw: str,
    bundle: DictionaryBundle,
    in_fusebox: bool = False,
) -> Optional[str]:
    t = clean_raw_text(raw)
    if not t or len(t) > 9:
        return None
    # Preserve lowercase check for single-character wire continuation letters (a, b, c, d, e, f, m, t, u...)
    if len(t) == 1:
        if in_fusebox:
            return None  # single letters inside fusebox are never components (they are rails/pins)
        if t in SINGLE_LETTER_COMPONENTS:
            return t
        return None

    tu = t.upper()
    if tu in NOISE_TOKENS:
        return None
    # Reject relay pin ratios like 4/85, 3/30, 1/86, 2/87, 6/15, 4/31, 2/S, 2/15, 5/7, 1/49, 3/49a
    if "/" in tu and not tu.startswith("T"):
        return None
    # Reject pure numbers or amperages or temperatures
    if re.fullmatch(r"\d+[A-Za-z°%]*", tu):
        return None

    # Inside grey fusebox, only relays (J*) are components (fuses are handled separately)
    if in_fusebox:
        if tu[0] != "J":
            return None

    # Check T-connectors (case-sensitive for sub-letter!)
    if t[0] == "T" and not in_fusebox:
        tc = normalize_t_connector(t)
        if tc is not None:
            return tc

    # Direct exact hit in external legend_dict
    if bundle.components and tu in bundle.components:
        return tu

    # Known OCR specific repairs before general letter+digits parsing
    specific = {
        "HI": "H1", "HL": "H1",
        "CL": "C1", "CI": "C1",
        "KZ": "K7",
        "FOY": "F66", "FC6": "F66", "FO6": "F66", "F6B": "F66",
        "JS0": "J59", "J50": "J59", "J5G": "J59", "JSO": "J59",
        "JA": "J4",
        "FG": "F9",
        "EG": "E9",
        "N4L": "N41",
    }
    if tu in specific:
        cand = specific[tu]
        if not in_fusebox or cand.startswith("J"):
            return cand

    # General Letter + Digits component: e.g. J130, F18, G40, N41, K7, V7, M10, W6, Z5, E19, L16, S24
    head = t[0]
    if not head.isupper():
        return None
    if head in COMP_NUM_RANGES:
        rest = t[1:]
        # Avoid turning words like 'HB', 'RF', 'BL', 'DIN', 'ABS' into component codes
        if sum(ch.isdigit() for ch in rest) == 0 and rest not in {"l", "I", "i", "z", "Z", "g", "b", "O", "o", "S", "B"}:
            return None
        rest_d = fix_digits(rest)
        if rest_d.isdigit():
            num = int(rest_d)
            lo, hi = COMP_NUM_RANGES[head]
            if lo <= num <= hi:
                cand = f"{head}{num}"
                if bundle.has_external_legend and bundle.components:
                    if cand in bundle.components:
                        return cand
                    # Repair spurious trailing vertical box border read as 'l'/'I'/'1' (e.g. 'G2l' -> 'G2')
                    if rest[-1] in {"l", "I", "1"} and len(rest) >= 2:
                        trimmed = f"{head}{int(fix_digits(rest[:-1]))}"
                        if trimmed in bundle.components:
                            return trimmed
                    # Reject non-dictionary bogus multi-char codes like 'Y15', 'G21', 'J50'
                    return None
                return cand

    return None


# ---------------- Multi-Pass Detection Pipeline ----------------

def run_tiled_ocr_pass(
    img: np.ndarray,
    ocr: RapidOCR,
    layout: PageLayout,
    bundle: DictionaryBundle,
) -> List[RawDetection]:
    """Pass A: 2 overlapping vertical halves upscaled to ~3650px canonical width (fast & crisp)."""
    H, W = img.shape[:2]
    scale = min(2.35, max(1.65, 3650.0 / W))

    x0, x1 = layout.x_min, layout.x_max
    y0, y1 = int(0.04 * H), int(max(layout.y_gnd_left, layout.y_gnd_right) + 0.008 * H)
    xm = (x0 + x1) // 2
    ov_x = int(0.035 * W)

    tiles = [
        (x0, y0, min(x1, xm + ov_x), y1),
        (max(x0, xm - ov_x), y0, x1, y1),
    ]

    dets: List[RawDetection] = []
    for tx0, ty0, tx1, ty1 in tiles:
        crop = img[ty0:ty1, tx0:tx1]
        up = cv2.resize(crop, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        res, _ = ocr(up, use_cls=False)
        if not res:
            continue
        for box, text, sc in res:
            score = float(sc)
            if score < 0.22:
                continue
            xs = [pt[0] / scale + tx0 for pt in box]
            ys = [pt[1] / scale + ty0 for pt in box]
            bx, by = min(xs), min(ys)
            bw, bh = max(xs) - bx, max(ys) - by
            det = classify_ocr_token(text, bx, by, bw, bh, score, layout, bundle, source="tile")
            if det is not None:
                dets.append(det)
    return dets


def classify_ocr_token(
    raw_text: str,
    x: float,
    y: float,
    w: float,
    h: float,
    score: float,
    layout: PageLayout,
    bundle: DictionaryBundle,
    source: str,
) -> Optional[RawDetection]:
    H, W = layout.height, layout.width
    cx, cy = x + w / 2.0, y + h / 2.0
    y_fb = layout.y_fb(cx)
    y_gnd = layout.y_gnd(cx)

    # Ignore outside active x margins or below ground bar (track numbers & Russian title)
    if cx < layout.x_min or cx > layout.x_max:
        return None
    if cy > y_gnd + 0.004 * H or cy < 0.04 * H:
        return None

    # Zone 1: Ground bar circle strip (y_gnd - 0.032*H .. y_gnd + 0.002*H)
    if cy >= y_gnd - 0.030 * H:
        # Ground points are handled cleanly by dedicated Pass B3 (accept here only if right near ground line)
        if w <= 0.024 * W and h <= 0.025 * H and (y + h) >= y_gnd - 0.010 * H:
            g_code = normalize_ground(raw_text, bundle)
            if g_code is not None and score >= 0.50:
                return RawDetection(g_code, raw_text.strip(), "ground", x, y, w, h, score, source)
        return None

    # Zone 2: Fusebox pin connector strip right along y_fb
    if (y_fb - 0.015 * H) <= cy <= (y_fb + 0.038 * H):
        if w > 0.048 * W:
            return None
        pin = normalize_fusebox_pin(raw_text, bundle)
        if pin is not None:
            return RawDetection(pin, raw_text.strip(), "fusebox_pin", x, y, w, h, score, source)
        return None

    # Zone 3: Inside grey fusebox (above y_fb - 0.015*H)
    if cy < y_fb - 0.015 * H:
        clean_t = clean_raw_text(raw_text).upper()
        if cy < 0.125 * H and clean_t in {"30", "15", "X", "31", "50"}:
            return RawDetection(clean_t, raw_text.strip(), "terminal", x, y, w, h, score, source)
        # Strict fuse match when not anchored to a yellow fuse bar (prevents '5SAS' -> 'S5')
        if re.fullmatch(r"S[0-9lIiOB]{1,2}", clean_t) or clean_t == "STE":
            f_code = normalize_fuse(raw_text, bundle)
            if f_code is not None and f_code != "S":
                return RawDetection(f_code, raw_text.strip(), "fuse", x, y, w, h, score, source)
        # Relays inside fusebox (J2..J243)
        c_code = normalize_component(raw_text, bundle, in_fusebox=True)
        if c_code is not None:
            return RawDetection(c_code, raw_text.strip(), "component", x, y, w, h, score, source)
        return None

    # Zone 4: Main wiring & component area
    c_code = normalize_component(raw_text, bundle, in_fusebox=False)
    if c_code is not None:
        return RawDetection(c_code, raw_text.strip(), "component", x, y, w, h, score, source)
    return None


def run_fusebox_pin_pass(
    img: np.ndarray,
    ocr: RapidOCR,
    layout: PageLayout,
    bundle: DictionaryBundle,
    prefix: np.ndarray,
    suffix: np.ndarray,
) -> List[RawDetection]:
    """Pass B1: High-res white-padded chunks + line-erased morph blobs along y_fb."""
    H, W = img.shape[:2]
    s = W / 2200.0
    dets: List[RawDetection] = []

    halves = (
        [(layout.x_min, layout.x_max, layout.y_fb_left)]
        if layout.is_single_diagram
        else [
            (layout.x_min, int(0.50 * W), layout.y_fb_left),
            (int(0.50 * W), layout.x_max, layout.y_fb_right),
        ]
    )

    scale = min(2.8, max(2.3, 4900.0 / W))
    chunk_w = int(560 * s)
    step_w = int(490 * s)

    v = np.max(img, axis=2)

    for hx0, hx1, y_fb in halves:
        sy0 = max(0, int(y_fb - 0.014 * H))
        sy1 = min(H, int(y_fb + 0.036 * H))

        # B1a: White-padded high-res chunks via DBNet + Rec
        for cx0 in range(max(layout.x_min, hx0 - int(14 * s)), hx1, step_w):
            cx1 = min(hx1, cx0 + chunk_w)
            if cx1 - cx0 < int(40 * s):
                continue
            sub = img[sy0:sy1, cx0:cx1]
            sub_up = cv2.resize(sub, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            pad_y, pad_x = 75, 36
            padded = cv2.copyMakeBorder(sub_up, pad_y, pad_y, pad_x, pad_x, cv2.BORDER_CONSTANT, value=(255, 255, 255))
            res, _ = ocr(padded, use_cls=False)
            if not res:
                continue
            for box, text, sc in res:
                score = float(sc)
                if score < 0.25:
                    continue
                xs = [(pt[0] - pad_x) / scale + cx0 for pt in box]
                ys = [(pt[1] - pad_y) / scale + sy0 for pt in box]
                bx, by = min(xs), min(ys)
                bw, bh = max(xs) - bx, max(ys) - by
                if bw > 0.048 * W:
                    # Sometimes two close pins merge with a space, e.g., 'U2/12 D/1' or 'G1/3 M/4'
                    parts = [p for p in text.strip().split() if p]
                    if len(parts) >= 2:
                        seg_w = bw / len(parts)
                        for idx, ptxt in enumerate(parts):
                            pin = normalize_fusebox_pin(ptxt, bundle)
                            if pin is not None:
                                dets.append(RawDetection(pin, ptxt, "fusebox_pin", bx + idx * seg_w, by, seg_w, bh, score * 0.92, "pin_split"))
                    continue
                pin = normalize_fusebox_pin(text, bundle)
                if pin is not None:
                    dets.append(RawDetection(pin, text.strip(), "fusebox_pin", bx, by, bw, bh, score, "pin_chunk"))

        # B1b: Line-erased morphological text blobs along the pin strip (catches L1, L2, L3, L4, B1, P, N touching wires!)
        strip_v = v[sy0:sy1, hx0:hx1]
        dark = (strip_v < 165).astype(np.uint8) * 255
        h_ln = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((1, max(16, int(22 * s))), np.uint8))
        v_ln = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((max(14, int(18 * s)), 1), np.uint8))
        lines = cv2.dilate(cv2.bitwise_or(h_ln, v_ln), np.ones((3, 3), np.uint8))
        tm = cv2.bitwise_and(dark, cv2.bitwise_not(lines))
        # Tight horizontal close so adjacent pins don't merge with socket arcs
        grp = cv2.morphologyEx(tm, cv2.MORPH_CLOSE, np.ones((max(3, int(3 * s)), max(5, int(6 * s))), np.uint8))
        num, _, stats, _ = cv2.connectedComponentsWithStats(grp)
        crops, boxes = [], []
        for i in range(1, num):
            x, y, w, h, area = stats[i]
            if int(8 * s) <= h <= int(28 * s) and int(5 * s) <= w <= int(62 * s) and area >= int(16 * s * s):
                # Erase vertical wires inside the RGB crop by whitening pixels in lines? Just crop slightly tight
                pad = max(2, int(3 * s))
                px0 = max(hx0, hx0 + x - pad)
                py0 = max(sy0, sy0 + y - pad)
                px1 = min(hx1, hx0 + x + w + pad)
                py1 = min(sy1, sy0 + y + h + pad)
                crops.append(img[py0:py1, px0:px1])
                boxes.append((hx0 + x, sy0 + y, w, h))
        rec_list = batch_recognize_crops(ocr, crops, prefix, suffix, use_prefix=True)
        for (bx, by, bw, bh), (txt, sc) in zip(boxes, rec_list):
            if sc < 0.50 or not txt:
                continue
            pin = normalize_fusebox_pin(txt, bundle)
            if pin is not None:
                dets.append(RawDetection(pin, txt, "fusebox_pin", bx, by, bw, bh, sc, "pin_morph"))

    return dets


def run_fuse_pass(
    img: np.ndarray,
    ocr: RapidOCR,
    layout: PageLayout,
    bundle: DictionaryBundle,
    fuse_bars: List[Tuple[int, int, int, int]],
) -> List[RawDetection]:
    """Pass B2: Focused 3x OCR around every detected yellow vertical fuse bar inside the fusebox."""
    H, W = img.shape[:2]
    s = W / 2200.0
    dets: List[RawDetection] = []
    scale = min(3.4, max(2.6, 6200.0 / W))

    for fx, fy, fw, fh in fuse_bars:
        cx0 = max(layout.x_min, fx - int(58 * s))
        cx1 = min(layout.x_max, fx + fw + int(68 * s))
        cy0 = max(int(0.05 * H), fy - int(18 * s))
        cy1 = min(int(layout.y_fb(fx + fw / 2) - 2), fy + fh + int(18 * s))
        sub = img[cy0:cy1, cx0:cx1]
        if sub.size == 0:
            continue
        sub_up = cv2.resize(sub, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        pad = 45
        padded = cv2.copyMakeBorder(sub_up, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        res, _ = ocr(padded, use_cls=False)

        best_code = None
        best_raw = ""
        best_sc = 0.0
        best_lbox = (fx, fy, fw, fh)
        amp_text = None
        amp_box = None

        for box, txt, sc in (res or []):
            score = float(sc)
            xs = [(pt[0] - pad) / scale + cx0 for pt in box]
            ys = [(pt[1] - pad) / scale + cy0 for pt in box]
            bx, by, bw, bh = min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
            ct = clean_raw_text(txt).upper()
            if re.fullmatch(r"\d{1,2}A", ct):
                amp_text = ct
                amp_box = (bx, by, bw, bh)
                continue
            fc = normalize_fuse(txt, bundle)
            if fc is not None:
                # Prefer numbered fuse S1..S22 over bare S
                rank = (1 if fc != "S" else 0, score)
                best_rank = (1 if (best_code and best_code != "S") else 0, best_sc)
                if best_code is None or rank > best_rank:
                    best_code = fc
                    best_raw = txt.strip()
                    best_sc = score
                    best_lbox = (int(bx), int(by), int(bw), int(bh))

        if best_code is None and amp_text is not None:
            # Yellow vertical fuse bar + amperage (e.g. 30A / 20A) -> bare S fuse!
            best_code = "S"
            best_raw = f"S {amp_text}"
            best_sc = 0.72
            best_lbox = (int(amp_box[0]), int(amp_box[1]), int(amp_box[2]), int(amp_box[3]))
        elif best_code == "S" and amp_text is not None:
            best_raw = f"S {amp_text}"

        if best_code is not None:
            # Expanded fuse hitbox covering yellow bar + brackets + text
            ux0 = min(fx - int(6 * s), best_lbox[0])
            uy0 = min(fy - int(10 * s), best_lbox[1])
            ux1 = max(fx + fw + int(6 * s), best_lbox[0] + best_lbox[2])
            uy1 = max(fy + fh + int(10 * s), best_lbox[1] + best_lbox[3])
            if amp_box is not None:
                ux0 = min(ux0, int(amp_box[0]))
                uy0 = min(uy0, int(amp_box[1]))
                ux1 = max(ux1, int(amp_box[0] + amp_box[2]))
                uy1 = max(uy1, int(amp_box[1] + amp_box[3]))
            dets.append(RawDetection(
                code=best_code,
                raw=best_raw,
                type="fuse",
                x=best_lbox[0], y=best_lbox[1], w=best_lbox[2], h=best_lbox[3],
                confidence=max(best_sc, 0.65),
                source="fuse_bar",
                extra_box=(int(ux0), int(uy0), int(ux1 - ux0), int(uy1 - uy0)),
            ))
    return dets


def extract_ellipse_interior(crop: np.ndarray, inset: int) -> np.ndarray:
    h, w = crop.shape[:2]
    ix0 = min(inset, max(0, w // 4))
    iy0 = min(inset, max(0, h // 4))
    ix1 = max(ix0 + 4, w - ix0)
    iy1 = max(iy0 + 4, h - iy0)
    inner = crop[iy0:iy1, ix0:ix1]
    ch, cw = inner.shape[:2]
    mask = np.zeros((ch, cw), dtype=np.uint8)
    cv2.ellipse(mask, (cw // 2, ch // 2), (max(1, cw // 2), max(1, ch // 2)), 0, 0, 360, 255, -1)
    return np.where(mask[:, :, None] > 0, inner, 255)


def crop_circle_r_stretched(crop: np.ndarray, ix: int, iy: int) -> np.ndarray:
    h, w = crop.shape[:2]
    mask = np.zeros((h, w), dtype=np.uint8)
    cv2.ellipse(mask, (w // 2, h // 2), (max(2, w // 2 - ix), max(2, h // 2 - iy)), 0, 0, 360, 255, -1)
    out = np.where(mask[:, :, None] > 0, crop, 255)
    y0, y1 = max(0, iy - 1), min(h, h - iy + 1)
    x0, x1 = max(0, ix - 1), min(w, w - ix + 1)
    inner = out[y0:y1, x0:x1]
    r = inner[:, :, 2]
    bg = float(np.percentile(r, 90))
    lo = max(30.0, bg - 135.0)
    hi = max(lo + 40.0, bg - 12.0)
    st = np.clip((r.astype(np.float32) - lo) * (255.0 / (hi - lo)), 0, 255).astype(np.uint8)
    return cv2.cvtColor(st, cv2.COLOR_GRAY2BGR)


def crop_circle_core(crop: np.ndarray) -> np.ndarray:
    """Pure central interior for single-digit ground circles like (1) and (2)."""
    h, w = crop.shape[:2]
    x0, x1 = int(w * 0.24), max(int(w * 0.24) + 4, int(w * 0.76))
    y0, y1 = int(h * 0.18), max(int(h * 0.18) + 4, int(h * 0.82))
    inner = crop[y0:y1, x0:x1]
    r = inner[:, :, 2]
    bg = float(np.percentile(r, 90))
    lo = max(30.0, bg - 130.0)
    hi = max(lo + 35.0, bg - 12.0)
    st = np.clip((r.astype(np.float32) - lo) * (255.0 / (hi - lo)), 0, 255).astype(np.uint8)
    return cv2.cvtColor(st, cv2.COLOR_GRAY2BGR)


def run_ground_circle_pass(
    img: np.ndarray,
    ocr: RapidOCR,
    layout: PageLayout,
    bundle: DictionaryBundle,
    prefix: np.ndarray,
    suffix: np.ndarray,
) -> List[RawDetection]:
    """Pass B3: Detect all ground circles sitting right above y_ground + 3-variant ensemble OCR."""
    H, W = img.shape[:2]
    s = W / 2200.0
    dets: List[RawDetection] = []

    halves = (
        [(layout.x_min, layout.x_max, layout.y_gnd_left)]
        if layout.is_single_diagram
        else [
            (layout.x_min, int(0.50 * W), layout.y_gnd_left),
            (int(0.50 * W), layout.x_max, layout.y_gnd_right),
        ]
    )

    crops: List[np.ndarray] = []
    boxes: List[Tuple[int, int, int, int]] = []
    for hx0, hx1, y_gnd in halves:
        gy0 = max(0, int(y_gnd - 0.032 * H))
        gy1 = min(H, int(y_gnd + 0.002 * H))
        gstrip = img[gy0:gy1, hx0:hx1]
        # Adaptive R-channel threshold so pale-blue scans like p30 also catch all ground circles
        bg_r = float(np.percentile(gstrip[:, :, 2], 85))
        r_thresh = min(178, max(145, int(bg_r - 36)))
        dark = (gstrip[:, :, 2] < r_thresh).astype(np.uint8) * 255
        h_ln = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((1, max(16, int(24 * s))), np.uint8))
        v_ln = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((max(16, int(24 * s)), 1), np.uint8))
        clean = cv2.bitwise_and(dark, cv2.bitwise_not(cv2.dilate(cv2.bitwise_or(h_ln, v_ln), np.ones((3, 3), np.uint8))))
        grp = cv2.morphologyEx(clean, cv2.MORPH_CLOSE, np.ones((max(3, int(4 * s)), max(3, int(4 * s))), np.uint8))
        num, _, stats, _ = cv2.connectedComponentsWithStats(grp)
        for i in range(1, num):
            x, y, w, h, area = stats[i]
            if int(13 * s) <= w <= int(45 * s) and int(13 * s) <= h <= int(36 * s) and area >= int(50 * s * s):
                # Must sit right ON the ground line (rejects floating cross-ref boxes like [93], [94] above ground!)
                if (y + h) < (gy1 - gy0) - int(10 * s):
                    continue
                sub = gstrip[y:y + h, x:x + w]
                # Reject cyan/greenish filled cross-reference boxes
                sb, sg, sr = sub[:, :, 0].astype(np.int16), sub[:, :, 1].astype(np.int16), sub[:, :, 2].astype(np.int16)
                if float(((sb - sr > 30) & (sg - sr > 10)).mean()) > 0.35:
                    continue
                v1 = extract_ellipse_interior(sub, max(2, int(round(2.6 * s))))
                v2 = crop_circle_r_stretched(sub, max(1, int(round(1.5 * s))), max(2, int(round(3.0 * s))))
                v3 = crop_circle_core(sub)
                crops.extend([v1, v2, v3])
                boxes.append((hx0 + x, gy0 + y, w, h))

    rec_list = batch_recognize_crops(ocr, crops, prefix, suffix, use_prefix=True)
    for b_idx, (bx, by, bw, bh) in enumerate(boxes):
        cand_recs = rec_list[b_idx * 3:(b_idx + 1) * 3]
        best_code: Optional[str] = None
        best_rank: Tuple[int, int, float] = (-1, -1, -1.0)
        best_sc = 0.0
        for v_idx, (txt, sc) in enumerate(cand_recs):
            if sc < 0.40 or not txt:
                continue
            g_code = normalize_ground(txt, bundle)
            if g_code is None:
                continue
            in_dict = 1 if (bundle.grounds and g_code in bundle.grounds) else 0
            # Prefer 2-3 digit reads from v1/v2 over truncated 1-digit reads (e.g. '119' over '19', '17' over '7', '81' over '8')
            digit_len = len(g_code) if v_idx < 2 else (1 if len(g_code) == 1 else 0)
            rank = (in_dict, digit_len, sc)
            if rank > best_rank:
                best_rank = rank
                best_code = g_code
                best_sc = sc
        if best_code is not None:
            dets.append(RawDetection(
                code=best_code,
                raw=f"({best_code})",
                type="ground",
                x=bx, y=by, w=bw, h=bh,
                confidence=best_sc,
                source="ground_circle",
                extra_box=(int(bx - 2), int(by - 2), int(bw + 4), int(bh + 4)),
            ))
    return dets


def run_plus_circle_pass(
    img: np.ndarray,
    ocr: RapidOCR,
    layout: PageLayout,
    bundle: DictionaryBundle,
    shapes: Dict[str, List[Tuple[int, int, int, int]]],
    prefix: np.ndarray,
    suffix: np.ndarray,
) -> List[RawDetection]:
    """Pass B4: Detect plus-connection nodes in small circles (e.g. (C3), (X1), (E1), (G3)) in main area."""
    H, W = img.shape[:2]
    s = W / 2200.0
    y0 = int(max(layout.y_fb_left, layout.y_fb_right) + 0.025 * H)
    y1 = int(min(layout.y_gnd_left, layout.y_gnd_right) - 0.035 * H)
    roi = img[y0:y1, layout.x_min:layout.x_max]

    # Exclude pixels inside cyan boxes, red circles, yellow bulbs, yellow clusters
    excl = np.zeros(roi.shape[:2], dtype=bool)
    for key in ("cyan_boxes", "red_circles", "yellow_bulbs", "yellow_clusters"):
        for bx, by, bw, bh in shapes[key]:
            rx0 = max(0, bx - layout.x_min - 4)
            ry0 = max(0, by - y0 - 4)
            rx1 = min(roi.shape[1], bx + bw - layout.x_min + 4)
            ry1 = min(roi.shape[0], by + bh - y0 + 4)
            if rx1 > rx0 and ry1 > ry0:
                excl[ry0:ry1, rx0:rx1] = True

    # Circles are dark (R < 150) hollow rings
    dark = (roi[:, :, 2] < 150).astype(np.uint8) * 255
    dark[excl] = 0
    # Erase long straight wires so circles detach cleanly
    h_ln = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((1, max(20, int(28 * s))), np.uint8))
    v_ln = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((max(20, int(28 * s)), 1), np.uint8))
    clean = cv2.bitwise_and(dark, cv2.bitwise_not(cv2.dilate(cv2.bitwise_or(h_ln, v_ln), np.ones((3, 3), np.uint8))))
    # Close tiny 2px breaks where wire met circle rim
    closed = cv2.morphologyEx(clean, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))

    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    crops, boxes = [], []
    seen_centers: List[Tuple[float, float]] = []
    for cnt in contours:
        x, y, w, h = cv2.boundingRect(cnt)
        if not (int(17 * s) <= w <= int(44 * s) and int(17 * s) <= h <= int(44 * s)):
            continue
        ar = w / max(1, h)
        if not (0.76 <= ar <= 1.32):
            continue
        area = cv2.contourArea(cnt)
        perim = cv2.arcLength(cnt, True)
        if perim <= 0:
            continue
        circularity = 4.0 * math.pi * area / (perim * perim)
        if circularity < 0.62:
            continue
        # Must be mostly hollow ring with text inside (not solid filled dot)
        sub_mask = clean[y:y + h, x:x + w]
        fill_ratio = float((sub_mask > 0).mean())
        if not (0.14 <= fill_ratio <= 0.65):
            continue
        # Must have some dark text pixels in central 55% region
        cx0, cy0 = int(w * 0.22), int(h * 0.22)
        cx1, cy1 = int(w * 0.78), int(h * 0.78)
        center_ink = float((sub_mask[cy0:cy1, cx0:cx1] > 0).mean())
        if center_ink < 0.06:
            continue
        gx, gy = layout.x_min + x, y0 + y
        if any(abs(gx - sx) < 12 * s and abs(gy - sy) < 12 * s for sx, sy in seen_centers):
            continue
        seen_centers.append((gx, gy))
        inner = extract_ellipse_interior(roi[y:y + h, x:x + w], max(2, int(round(3.5 * s))))
        crops.append(inner)
        boxes.append((gx, gy, w, h))

    dets: List[RawDetection] = []
    rec_list = batch_recognize_crops(ocr, crops, prefix, suffix, use_prefix=True)
    for (bx, by, bw, bh), (txt, sc) in zip(boxes, rec_list):
        if sc < 0.42 or not txt:
            continue
        p_code = normalize_plus_node(txt, bundle)
        if p_code is not None:
            dets.append(RawDetection(
                code=p_code,
                raw=f"({p_code})",
                type="plus_node",
                x=bx, y=by, w=bw, h=bh,
                confidence=sc,
                source="plus_circle",
                extra_box=(int(bx - 2), int(by - 2), int(bw + 4), int(bh + 4)),
            ))
    return dets


def run_morph_text_pass(
    img: np.ndarray,
    ocr: RapidOCR,
    layout: PageLayout,
    bundle: DictionaryBundle,
    prefix: np.ndarray,
    suffix: np.ndarray,
) -> List[RawDetection]:
    """Pass C: HSV-Value morphological text-patch batch recognition (catches single letters, J4, inline T-connectors)."""
    H, W = img.shape[:2]
    s = W / 2200.0
    v = np.max(img, axis=2)
    b = img[:, :, 0].astype(np.int16)
    r = img[:, :, 2].astype(np.int16)

    # Adaptive dark threshold: cyan box V < 125, grey fusebox V < 142, white/yellow paper V < 160
    is_cyan = (b - r) > 32
    y_fb_min = min(layout.y_fb_left, layout.y_fb_right)
    in_fb_mask = np.zeros((H, W), dtype=bool)
    in_fb_mask[:y_fb_min, :] = True
    thresh = np.where(is_cyan, 125, np.where(in_fb_mask, 142, 160))
    dark = (v < thresh).astype(np.uint8) * 255

    lh = max(18, int(round(26 * s)))
    horiz = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((1, lh), np.uint8))
    vert = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((lh, 1), np.uint8))
    lines = cv2.dilate(cv2.bitwise_or(horiz, vert), np.ones((3, 3), np.uint8))
    tm = cv2.bitwise_and(dark, cv2.bitwise_not(lines))

    tm[:int(0.045 * H), :] = 0
    tm[int(min(layout.y_gnd_left, layout.y_gnd_right) - 0.030 * H):, :] = 0
    tm[:, :layout.x_min] = 0
    tm[:, layout.x_max:] = 0

    # Also mask out the fusebox pin strip (handled by dedicated Pass B1)
    for half_x0, half_x1, yfb in (
        [(0, W, layout.y_fb_left)]
        if layout.is_single_diagram
        else [(0, W // 2, layout.y_fb_left), (W // 2, W, layout.y_fb_right)]
    ):
        tm[max(0, int(yfb - 0.015 * H)):min(H, int(yfb + 0.036 * H)), half_x0:half_x1] = 0

    kw = max(5, int(round(8 * s)))
    kh = max(3, int(round(5 * s)))
    grp = cv2.morphologyEx(tm, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (kw, kh)))
    num, _, stats, _ = cv2.connectedComponentsWithStats(grp)

    crops, boxes = [], []
    pad = max(3, int(round(4 * s)))
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if not (int(10 * s) <= h <= int(44 * s) and int(5 * s) <= w <= int(105 * s) and area >= int(22 * s * s)):
            continue
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
        crops.append(img[y0:y1, x0:x1])
        boxes.append((x, y, w, h))

    dets: List[RawDetection] = []
    rec_list = batch_recognize_crops(ocr, crops, prefix, suffix, use_prefix=True)
    for (bx, by, bw, bh), (txt, sc) in zip(boxes, rec_list):
        if sc < 0.45 or not txt:
            continue
        # Strip inline connector CJK artifacts (由T329 -> T329, 申T2k -> T2k)
        det = classify_ocr_token(txt, bx, by, bw, bh, sc, layout, bundle, source="morph")
        if det is not None:
            # For single-letter components from morph pass, require decent height & score
            if det.type == "component" and len(det.code) == 1:
                if bh < int(14 * s) or sc < 0.62:
                    continue
            dets.append(det)
    return dets


def run_component_box_rescan_pass(
    img: np.ndarray,
    ocr: RapidOCR,
    layout: PageLayout,
    bundle: DictionaryBundle,
    shapes: Dict[str, List[Tuple[int, int, int, int]]],
    existing_dets: List[RawDetection],
    prefix: np.ndarray,
    suffix: np.ndarray,
) -> List[RawDetection]:
    """Pass D: Focused high-res rescan around unmatched visual boxes + yellow instrument clusters."""
    H, W = img.shape[:2]
    s = W / 2200.0
    scale = min(3.2, max(2.5, 5800.0 / W))
    dets: List[RawDetection] = []

    # D1: Scan yellow instrument cluster interiors at 2.4x upscale (catches K1, K2, K3, K5, G1, G3, G5, J6, J114!)
    yc_scale = min(2.8, max(2.2, 5000.0 / W))
    for yx, yy, yw, yh in shapes["yellow_clusters"]:
        pad_c = int(20 * s)
        cx0, cy0 = max(layout.x_min, yx - pad_c), max(int(0.05 * H), yy - pad_c)
        cx1, cy1 = min(layout.x_max, yx + yw + pad_c), min(int(layout.y_gnd(yx + yw / 2) - 0.02 * H), yy + yh + pad_c)
        sub = img[cy0:cy1, cx0:cx1]
        if sub.size == 0:
            continue
        sub_up = cv2.resize(sub, (0, 0), fx=yc_scale, fy=yc_scale, interpolation=cv2.INTER_CUBIC)
        res, _ = ocr(sub_up, use_cls=False)
        for rbox, txt, sc in (res or []):
            score = float(sc)
            if score < 0.25:
                continue
            xs = [pt[0] / yc_scale + cx0 for pt in rbox]
            ys = [pt[1] / yc_scale + cy0 for pt in rbox]
            rx, ry = min(xs), min(ys)
            rw, rh = max(xs) - rx, max(ys) - ry
            det = classify_ocr_token(txt, rx, ry, rw, rh, score, layout, bundle, source="rescan_cluster")
            if det is not None and det.type == "component":
                dets.append(det)

    # D2: Rescan ONLY visual boxes (cyan boxes, red motor circles, yellow bulbs) that have NO strong label yet!
    comp_dets = [d for d in existing_dets if d.type == "component"] + dets
    visual_targets = (
        [(b, "cyan") for b in shapes["cyan_boxes"]]
        + [(b, "red") for b in shapes["red_circles"]]
        + [(b, "bulb") for b in shapes["yellow_bulbs"]]
    )

    morph_crops: List[np.ndarray] = []
    morph_boxes: List[Tuple[int, int, int, int]] = []
    v = np.max(img, axis=2)

    for (bx, by, bw, bh), kind in visual_targets:
        margin = int(38 * s)
        near = [
            d for d in comp_dets
            if (bx - margin) <= (d.x + d.w / 2.0) <= (bx + bw + margin)
            and (by - margin) <= (d.y + d.h / 2.0) <= (by + bh + margin)
            and not (d.code.startswith("T") and len(d.code) >= 2)
        ]
        # Skip if already strongly matched by a multi-char component OR confident standalone single-letter component
        if any(
            (len(d.code) >= 2 and d.confidence >= 0.55)
            or (len(d.code) == 1 and d.code in {"A", "B", "C", "D", "G", "H", "N", "O", "P", "Q", "T"} and d.confidence >= 0.68)
            for d in near
        ):
            continue

        pad_crop = int(42 * s)
        cx0 = max(layout.x_min, bx - pad_crop)
        cy0 = max(int(0.045 * H), by - pad_crop)
        cx1 = min(layout.x_max, bx + bw + pad_crop)
        cy1 = min(int(layout.y_gnd(bx + bw / 2) - 0.02 * H), by + bh + pad_crop)
        if cx1 - cx0 < 20 or cy1 - cy0 < 20:
            continue
        sub = img[cy0:cy1, cx0:cx1]
        sub_up = cv2.resize(sub, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        bpad = 40
        padded = cv2.copyMakeBorder(sub_up, bpad, bpad, bpad, bpad, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        res, _ = ocr(padded, use_cls=False)
        found_strong = False
        for rbox, txt, sc in (res or []):
            score = float(sc)
            if score < 0.25:
                continue
            xs = [(pt[0] - bpad) / scale + cx0 for pt in rbox]
            ys = [(pt[1] - bpad) / scale + cy0 for pt in rbox]
            rx, ry = min(xs), min(ys)
            rw, rh = max(xs) - rx, max(ys) - ry
            det = classify_ocr_token(txt, rx, ry, rw, rh, score, layout, bundle, source=f"rescan_{kind}")
            if det is not None and det.type == "component":
                dets.append(det)
                found_strong = True

        # If DBNet STILL found nothing around a truly unmatched cyan box (e.g. single-letter 'O' on top of box or 'K7' right of box),
        # check isolated dark text blobs strictly OUTSIDE the cyan rectangle!
        if not found_strong and not near and kind == "cyan":
            sub_v = v[cy0:cy1, cx0:cx1].copy()
            # Mask out the cyan box interior + 2px border so text sitting just outside detaches cleanly!
            ix0, iy0 = max(0, bx - cx0 - 2), max(0, by - cy0 - 2)
            ix1, iy1 = min(cx1 - cx0, bx + bw - cx0 + 2), min(cy1 - cy0, by + bh - cy0 + 2)
            sub_v[iy0:iy1, ix0:ix1] = 255
            dk = (sub_v < 155).astype(np.uint8) * 255
            hl = cv2.morphologyEx(dk, cv2.MORPH_OPEN, np.ones((1, max(14, int(20 * s))), np.uint8))
            vl = cv2.morphologyEx(dk, cv2.MORPH_OPEN, np.ones((max(14, int(20 * s)), 1), np.uint8))
            tm = cv2.bitwise_and(dk, cv2.bitwise_not(cv2.dilate(cv2.bitwise_or(hl, vl), np.ones((3, 3), np.uint8))))
            grp = cv2.morphologyEx(tm, cv2.MORPH_CLOSE, np.ones((max(4, int(5 * s)), max(6, int(9 * s))), np.uint8))
            num, _, stats, _ = cv2.connectedComponentsWithStats(grp)
            for i in range(1, num):
                x, y, w, h, area = stats[i]
                if int(12 * s) <= h <= int(38 * s) and int(8 * s) <= w <= int(68 * s) and area >= int(30 * s * s):
                    gx, gy = cx0 + x, cy0 + y
                    px0, py0 = max(0, gx - 4), max(0, gy - 4)
                    px1, py1 = min(W, gx + w + 4), min(H, gy + h + 4)
                    # Whiten the cyan box pixels inside the crop too so box border doesn't corrupt 'K7' or 'O'
                    cp = img[py0:py1, px0:px1].copy()
                    cb_x0, cb_y0 = max(0, bx - px0 - 1), max(0, by - py0 - 1)
                    cb_x1, cb_y1 = min(cp.shape[1], bx + bw - px0 + 1), min(cp.shape[0], by + bh - py0 + 1)
                    if cb_x1 > cb_x0 and cb_y1 > cb_y0:
                        cp[cb_y0:cb_y1, cb_x0:cb_x1] = 255
                    morph_crops.append(cp)
                    morph_boxes.append((gx, gy, w, h))

    if morph_crops:
        recs = batch_recognize_crops(ocr, morph_crops, prefix, suffix, use_prefix=True)
        for (gx, gy, gw, gh), (txt, sc) in zip(morph_boxes, recs):
            if sc < 0.50 or not txt:
                continue
            # Also handle 'O'/'ol'/'Ol' right on top of distributor cyan box -> 'O' (never tiny terminal circle 'o'/'0')
            ct = clean_raw_text(txt)
            if ct in {"O", "ol", "Ol"} and gh >= int(16 * s) and gw <= int(28 * s):
                dets.append(RawDetection("O", txt, "component", gx, gy, gw, gh, sc, "rescan_cyan_morph"))
                continue
            det = classify_ocr_token(txt, gx, gy, gw, gh, sc, layout, bundle, source="rescan_cyan_morph")
            if det is not None and det.type == "component":
                dets.append(det)

    return dets


# ---------------- Post-Processing: Noise Filtering, Deduplication & Smart Box Expansion ----------------

def box_distance(ax: float, ay: float, aw: float, ah: float, bx: float, by: float, bw: float, bh: float) -> float:
    dx = max(0.0, max(ax - (bx + bw), bx - (ax + aw)))
    dy = max(0.0, max(ay - (by + bh), by - (ay + ah)))
    return math.hypot(dx, dy)


def box_iou(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> float:
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax0 + aw, bx0 + bw), min(ay0 + ah, by0 + bh)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    union = aw * ah + bw * bh - inter
    return inter / max(1e-6, union)


def filter_single_letter_noise(
    dets: List[RawDetection],
    img: np.ndarray,
    layout: PageLayout,
    shapes: Dict[str, List[Tuple[int, int, int, int]]],
) -> List[RawDetection]:
    """Eliminate single-letter terminal markings (X/P/S under ignition switch D, (K) inside relay icon,
    (M) inside motor icon, R/L on turn-signal switch, G/W on oil switch, A inside J114, etc.)."""
    W = layout.width
    s = W / 2200.0
    d_boxes = []
    # Find cyan boxes that belong to ignition switch 'D'
    d_labels = [d for d in dets if d.type == "component" and d.code == "D"]
    for cb in shapes["cyan_boxes"]:
        for dl in d_labels:
            if box_distance(dl.x, dl.y, dl.w, dl.h, *cb) < 35 * s:
                d_boxes.append(cb)

    kept: List[RawDetection] = []
    for d in dets:
        if d.type != "component" or len(d.code) != 1:
            kept.append(d)
            continue

        cx, cy = d.x + d.w / 2.0, d.y + d.h / 2.0
        # 1. Single-letter 'X', 'P', 'S' right along bottom/side of ignition switch D's cyan box are terminal markings!
        if d.code in {"X", "P", "S"}:
            if any(box_distance(d.x, d.y, d.w, d.h, *db) < 32 * s for db in d_boxes):
                continue
        # 2. Single-letter inside a red motor circle (M) is icon, never component!
        if any(rx <= cx <= rx + rw and ry <= cy <= ry + rh for (rx, ry, rw, rh) in shapes["red_circles"]):
            continue
        # 3. Single-letter inside a yellow instrument cluster box (e.g. terminal 'A' next to J114) is almost never standalone
        if d.code in {"A", "R", "L", "X", "P", "W", "G"}:
            if any(yx <= cx <= yx + yw and yy <= cy <= yy + yh for (yx, yy, yw, yh) in shapes["yellow_clusters"]):
                continue
        # 4. Single-letter 'R' or 'L' tiny terminal markers near switches (E2, E3, etc.): require size >= 18*s for real radio R
        if d.code == "R" and d.h < 18 * s:
            continue
        # 5. Single-letter 'A' (battery) only sits in lower half near battery symbol (not tiny '49a' fragments in upper half!)
        if d.code == "A" and (d.h < 16 * s or d.confidence < 0.68 or cy < layout.height * 0.50):
            continue
        # 6. Single-letter 'G' or 'W' or 'P'/'X'/'T'/'U'/'V' tiny terminal markings
        if d.code in {"G", "W", "X", "P", "T", "U", "V", "K"} and d.h < 15 * s:
            continue
        # 7. Check if a multi-char component with the SAME starting letter overlaps or sits within 18*s (e.g. 'F' vs 'F9' or 'K' vs 'K7')
        has_longer_same = False
        for o in dets:
            if o is d or o.type != "component" or len(o.code) < 2:
                continue
            if o.code.startswith(d.code) and box_distance(d.x, d.y, d.w, d.h, o.x, o.y, o.w, o.h) < 16 * s:
                has_longer_same = True
                break
        if has_longer_same:
            continue
        # 8. Reject small/weak 1-char terminal fragments (like '2/0' -> 'D' above G40, or 'X' above N68) sitting directly on a box that already has a different multi-char component!
        if d.h < 18 * s or d.confidence < 0.72:
            near_diff_box = False
            for cb in shapes["cyan_boxes"]:
                if box_distance(d.x, d.y, d.w, d.h, *cb) < 10 * s:
                    if any(
                        o is not d and o.type == "component" and len(o.code) >= 2 and not o.code.startswith("T")
                        and o.code[0] != d.code[0] and box_distance(o.x, o.y, o.w, o.h, *cb) < 16 * s
                        for o in dets
                    ):
                        near_diff_box = True
                        break
            if near_diff_box:
                continue

        kept.append(d)
    return kept


def deduplicate_detections(
    dets: List[RawDetection],
    layout: PageLayout,
    bundle: DictionaryBundle,
) -> List[RawDetection]:
    """Cluster overlapping / co-located detections across passes and pick the best canonical code."""
    s = layout.width / 2200.0

    # Priority: dedicated strip/bar/circle detectors + dictionary-verified + longer valid codes + higher confidence
    def det_rank(d: RawDetection) -> Tuple[int, int, int, float]:
        in_dict = 0
        base = d.code.split("/")[0]
        if d.type == "component" and (d.code in bundle.components or base in bundle.components):
            in_dict = 1
        elif d.type == "fuse" and d.code in bundle.fuses:
            in_dict = 1
        elif d.type == "ground" and d.code in bundle.grounds:
            in_dict = 1
        elif d.type == "plus_node" and d.code in bundle.plus_nodes:
            in_dict = 1
        elif d.type == "fusebox_pin":
            plug = d.code.split("/")[0] if "/" in d.code else d.code[0]
            if plug in bundle.ce2_plugs or plug in bundle.ce1_plugs:
                in_dict = 1

        src_prio = {
            "fuse_bar": 4,
            "ground_circle": 4,
            "plus_circle": 4,
            "rescan_cluster": 3,
            "pin_chunk": 3,
            "tile": 3,
            "rescan_cyan": 2,
            "rescan_red": 2,
            "rescan_bulb": 2,
            "rescan_cyan_morph": 2,
            "pin_split": 2,
            "pin_morph": 1,
            "morph": 1,
        }.get(d.source, 1)

        # Prefer numbered fuse over bare 'S', multi-char component over single-letter prefix
        len_bonus = len(d.code) if d.type in ("component", "fuse", "fusebox_pin") else 1
        if d.type == "fuse" and d.code == "S":
            len_bonus = 0
        return (in_dict, len_bonus, src_prio, d.confidence)

    # Sort best-first
    ordered = sorted(dets, key=det_rank, reverse=True)
    accepted: List[RawDetection] = []

    for d in ordered:
        dcx, dcy = d.x + d.w / 2.0, d.y + d.h / 2.0
        merged = False
        for a in accepted:
            acx, acy = a.x + a.w / 2.0, a.y + a.h / 2.0
            iou = box_iou((d.x, d.y, d.w, d.h), (a.x, a.y, a.w, a.h))
            dist = math.hypot(dcx - acx, dcy - acy)

            # Same location across passes?
            same_spot = False
            if a.type == d.type:
                if a.type == "fuse":
                    # Merge fuse detections near the same fuse bar
                    same_spot = (iou > 0.1 or dist < 55 * s)
                elif a.type == "fusebox_pin":
                    same_spot = (iou > 0.20 or (abs(dcx - acx) < 16 * s and abs(dcy - acy) < 14 * s))
                elif a.type in ("ground", "plus_node"):
                    same_spot = (iou > 0.15 or dist < 24 * s)
                else:
                    same_spot = (iou > 0.22 or dist < 22 * s)
            else:
                # Never allow a plus_circle / ground_circle / fuse_bar to also duplicate as component at exact same spot
                if (a.type in ("plus_node", "ground", "fuse", "fusebox_pin")) and (iou > 0.25 or dist < 18 * s):
                    same_spot = True
                elif d.type in ("plus_node", "ground", "fuse") and (iou > 0.25 or dist < 18 * s):
                    # Dedicated circle/fuse overrides plain component at same spot!
                    a.code, a.raw, a.type, a.extra_box = d.code, d.raw, d.type, d.extra_box
                    same_spot = True

            if same_spot:
                # If a fuse_bar had bare 'S' and tile found 'S18' right next to it, upgrade code!
                if a.type == "fuse" and d.type == "fuse" and a.code == "S" and d.code != "S":
                    a.code = d.code
                    a.raw = d.raw
                # Preserve extra_box if other detection had one
                if a.extra_box is None and d.extra_box is not None:
                    a.extra_box = d.extra_box
                # Boost confidence slightly when multiple independent sources agree on exact same code
                if a.code == d.code and a.source != d.source:
                    a.confidence = min(0.99, max(a.confidence, d.confidence) + 0.08)
                merged = True
                break
        if not merged:
            accepted.append(d)

    return accepted


def expand_hitboxes(
    dets: List[RawDetection],
    layout: PageLayout,
    shapes: Dict[str, List[Tuple[int, int, int, int]]],
) -> List[Dict[str, Any]]:
    """Expand component hitboxes to cover their visual cyan box / red motor / yellow bulb / fuse bar
    while preserving exact label_box and splitting 2-label boxes cleanly."""
    H, W = layout.height, layout.width
    s = W / 2200.0

    # Prepare visual boxes available for component expansion
    # Prefer cyan boxes; include red circles & yellow bulbs that are NOT already inside a cyan box
    visual_boxes: List[Tuple[int, int, int, int, str]] = []
    for cb in shapes["cyan_boxes"]:
        visual_boxes.append((*cb, "cyan"))
    for rc in shapes["red_circles"]:
        rcx, rcy = rc[0] + rc[2] / 2.0, rc[1] + rc[3] / 2.0
        if not any(cx - 4 <= rcx <= cx + cw + 4 and cy - 4 <= rcy <= cy + ch + 4 for (cx, cy, cw, ch) in shapes["cyan_boxes"]):
            visual_boxes.append((*rc, "red"))
    for yb in shapes["yellow_bulbs"]:
        ycx, ycy = yb[0] + yb[2] / 2.0, yb[1] + yb[3] / 2.0
        if not any(cx - 4 <= ycx <= cx + cw + 4 and cy - 4 <= ycy <= cy + ch + 4 for (cx, cy, cw, ch) in shapes["cyan_boxes"]):
            visual_boxes.append((*yb, "bulb"))

    # Assign each component (non-T connector) to at most ONE nearest visual box within threshold
    box_to_dets: Dict[int, List[int]] = {}
    for idx, d in enumerate(dets):
        if d.type != "component":
            continue
        # Inline connectors T1a, T2a/1, T28/16, T32/9, T5e/4 should NOT hijack an adjacent component's cyan box!
        if d.code.startswith("T") and len(d.code) >= 2:
            continue
        best_vidx = None
        best_dist = 1e9
        for vidx, (vx, vy, vw, vh, vkind) in enumerate(visual_boxes):
            # Fusebox relays only match cyan boxes inside fusebox; main components only match boxes outside fusebox
            d_in_fb = (d.y + d.h / 2.0) < layout.y_fb(d.x + d.w / 2.0)
            v_in_fb = (vy + vh / 2.0) < layout.y_fb(vx + vw / 2.0)
            if d_in_fb != v_in_fb:
                continue
            # Lamps (K, M, W, L) can match bulbs or cyan; motors (V, G6, G23, B) can match red or cyan
            if vkind == "bulb" and d.code[0] not in {"K", "M", "W", "L", "X", "H"}:
                continue
            if vkind == "red" and d.code[0] not in {"V", "G", "B"}:
                continue
            dist = box_distance(d.x, d.y, d.w, d.h, vx, vy, vw, vh)
            max_d = (34.0 if vkind == "cyan" else 28.0) * s
            if dist <= max_d and dist < best_dist:
                best_dist = dist
                best_vidx = vidx
        if best_vidx is not None:
            box_to_dets.setdefault(best_vidx, []).append(idx)

    expanded_boxes: Dict[int, Tuple[int, int, int, int]] = {}
    for vidx, d_indices in box_to_dets.items():
        vx, vy, vw, vh, vkind = visual_boxes[vidx]
        if len(d_indices) == 1:
            di = d_indices[0]
            d = dets[di]
            ux0 = min(vx, int(d.x))
            uy0 = min(vy, int(d.y))
            ux1 = max(vx + vw, int(d.x + d.w))
            uy1 = max(vy + vh, int(d.y + d.h))
            expanded_boxes[di] = (ux0, uy0, ux1 - ux0, uy1 - uy0)
        elif len(d_indices) == 2:
            # Verify both labels genuinely belong to this shared box (prevents nearby F26 from stealing half of J130!)
            i0, i1 = d_indices
            d0, d1 = dets[i0], dets[i1]
            dist0 = box_distance(d0.x, d0.y, d0.w, d0.h, vx, vy, vw, vh)
            dist1 = box_distance(d1.x, d1.y, d1.w, d1.h, vx, vy, vw, vh)
            same_family = (d0.code[0] == d1.code[0]) or ({d0.code, d1.code} in ({"P", "Q"}, {"N23", "S24"}))
            if not same_family and abs(dist0 - dist1) > 10 * s and max(dist0, dist1) > 14 * s:
                winner = i0 if dist0 < dist1 else i1
                dw = dets[winner]
                ux0, uy0 = min(vx, int(dw.x)), min(vy, int(dw.y))
                ux1, uy1 = max(vx + vw, int(dw.x + dw.w)), max(vy + vh, int(dw.y + dw.h))
                expanded_boxes[winner] = (ux0, uy0, ux1 - ux0, uy1 - uy0)
                continue
            # Cleanly split shared visual box (e.g. C/C1 alternator+regulator, P/Q spark plugs, F22/F1, E48/E43)
            c0x, c0y = d0.x + d0.w / 2.0, d0.y + d0.h / 2.0
            c1x, c1y = d1.x + d1.w / 2.0, d1.y + d1.h / 2.0
            if abs(c0y - c1y) > abs(c0x - c1x):
                # Split horizontally (top vs bottom)
                mid_y = int(round((c0y + c1y) / 2.0))
                mid_y = max(vy + vh // 4, min(vy + 3 * vh // 4, mid_y))
                top_i, bot_i = (i0, i1) if c0y < c1y else (i1, i0)
                dt, db = dets[top_i], dets[bot_i]
                expanded_boxes[top_i] = (
                    min(vx, int(dt.x)), min(vy, int(dt.y)),
                    max(vx + vw, int(dt.x + dt.w)) - min(vx, int(dt.x)),
                    max(mid_y, int(dt.y + dt.h)) - min(vy, int(dt.y)),
                )
                expanded_boxes[bot_i] = (
                    min(vx, int(db.x)), min(mid_y, int(db.y)),
                    max(vx + vw, int(db.x + db.w)) - min(vx, int(db.x)),
                    max(vy + vh, int(db.y + db.h)) - min(mid_y, int(db.y)),
                )
            else:
                # Split vertically (left vs right)
                mid_x = int(round((c0x + c1x) / 2.0))
                mid_x = max(vx + vw // 4, min(vx + 3 * vw // 4, mid_x))
                left_i, right_i = (i0, i1) if c0x < c1x else (i1, i0)
                dl, dr = dets[left_i], dets[right_i]
                expanded_boxes[left_i] = (
                    min(vx, int(dl.x)), min(vy, int(dl.y)),
                    max(mid_x, int(dl.x + dl.w)) - min(vx, int(dl.x)),
                    max(vy + vh, int(dl.y + dl.h)) - min(vy, int(dl.y)),
                )
                expanded_boxes[right_i] = (
                    min(mid_x, int(dr.x)), min(vy, int(dr.y)),
                    max(vx + vw, int(dr.x + dr.w)) - min(mid_x, int(dr.x)),
                    max(vy + vh, int(dr.y + dr.h)) - min(vy, int(dr.y)),
                )
        # If >=3 distinct labels share one visual box, keep individual padded label boxes (do not merge!)

    items: List[Dict[str, Any]] = []
    # Sort neatly top-to-bottom, left-to-right
    order = sorted(range(len(dets)), key=lambda i: (int(dets[i].y // 40), int(dets[i].x)))
    for out_idx, di in enumerate(order):
        d = dets[di]
        lx = max(0, int(round(d.x)))
        ly = max(0, int(round(d.y)))
        lw = max(8, int(round(d.w)))
        lh = max(8, int(round(d.h)))

        if di in expanded_boxes:
            x, y, w, h = expanded_boxes[di]
        elif d.extra_box is not None:
            x, y, w, h = d.extra_box
        else:
            pad_x = max(4, int(round(5 * s)))
            pad_y = max(4, int(round(5 * s)))
            x = max(0, lx - pad_x)
            y = max(0, ly - pad_y)
            w = min(W - x, lw + 2 * pad_x)
            h = min(H - y, lh + 2 * pad_y)
            if d.type == "fusebox_pin":
                # Extend slightly upward toward the fusebox plug socket arc
                up_ext = int(round(8 * s))
                ny = max(0, y - up_ext)
                h += (y - ny)
                y = ny

        x = max(0, min(W - 1, int(x)))
        y = max(0, min(H - 1, int(y)))
        w = max(8, min(W - x, int(w)))
        h = max(8, min(H - y, int(h)))

        items.append({
            "id": f"item_{out_idx}",
            "code": d.code,
            "raw": d.raw,
            "type": d.type,
            "x": x,
            "y": y,
            "w": w,
            "h": h,
            "label_box": [lx, ly, lw, lh],
            "confidence": round(float(d.confidence), 3),
        })

    return items


# ---------------- Page Runner & Debug Visualization ----------------

_WORKER_OCR: Optional[RapidOCR] = None
_WORKER_BUNDLE: Optional[DictionaryBundle] = None


def _init_worker(legend_path: str, toc_path: str):
    global _WORKER_OCR, _WORKER_BUNDLE
    _WORKER_OCR = RapidOCR(
        box_thresh=0.20,
        text_score=0.20,
        use_angle_cls=False,
        intra_op_num_threads=1,
        inter_op_num_threads=1,
    )
    _WORKER_BUNDLE = load_dictionaries(legend_path, toc_path)


def process_page(
    page_num: int,
    img_dir: str,
    ocr: Optional[RapidOCR] = None,
    bundle: Optional[DictionaryBundle] = None,
    debug_dir: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    t0 = time.time()
    ocr = ocr or _WORKER_OCR
    bundle = bundle or _WORKER_BUNDLE
    assert ocr is not None and bundle is not None

    img_path = os.path.join(img_dir, f"page_{page_num}.jpg")
    img = cv2.imread(img_path)
    if img is None:
        raise FileNotFoundError(f"Could not read upright image: {img_path}")
    H, W = img.shape[:2]

    layout = detect_layout(img)
    shapes = detect_visual_shapes(img, layout)
    prefix, suffix = make_prefix_suffix()

    dets: List[RawDetection] = []
    dets.extend(run_tiled_ocr_pass(img, ocr, layout, bundle))
    dets.extend(run_fusebox_pin_pass(img, ocr, layout, bundle, prefix, suffix))
    dets.extend(run_fuse_pass(img, ocr, layout, bundle, shapes["fuse_bars"]))
    dets.extend(run_ground_circle_pass(img, ocr, layout, bundle, prefix, suffix))
    dets.extend(run_plus_circle_pass(img, ocr, layout, bundle, shapes, prefix, suffix))
    dets.extend(run_morph_text_pass(img, ocr, layout, bundle, prefix, suffix))
    dets.extend(run_component_box_rescan_pass(img, ocr, layout, bundle, shapes, dets, prefix, suffix))

    dets = filter_single_letter_noise(dets, img, layout, shapes)
    dets = deduplicate_detections(dets, layout, bundle)
    items = expand_hitboxes(dets, layout, shapes)

    for idx, it in enumerate(items):
        it["id"] = f"p{page_num}_{idx}"

    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        draw_debug_overlay(img, layout, items, os.path.join(debug_dir, f"debug_p{page_num}.jpg"))

    elapsed = time.time() - t0
    counts: Dict[str, int] = {}
    for it in items:
        counts[it["type"]] = counts.get(it["type"], 0) + 1
    print(f"Page {page_num:02d} ({W}x{H}): {len(items):3d} items {counts} in {elapsed:.2f}s", flush=True)

    return page_num, {
        "width": W,
        "height": H,
        "items": items,
    }


def draw_debug_overlay(img: np.ndarray, layout: PageLayout, items: List[Dict[str, Any]], out_path: str):
    vis = img.copy()
    W = layout.width
    # Draw detected y_fb and y_gnd reference lines (dashed/thin cyan & magenta)
    cv2.line(vis, (layout.x_min, layout.y_fb_left), (W // 2, layout.y_fb_left), (255, 0, 255), 1)
    cv2.line(vis, (W // 2, layout.y_fb_right), (layout.x_max, layout.y_fb_right), (255, 0, 255), 1)
    cv2.line(vis, (layout.x_min, layout.y_gnd_left), (W // 2, layout.y_gnd_left), (255, 0, 255), 1)
    cv2.line(vis, (W // 2, layout.y_gnd_right), (layout.x_max, layout.y_gnd_right), (255, 0, 255), 1)

    colors = {
        "component": (0, 180, 0),      # green
        "fuse": (0, 140, 255),         # orange
        "fusebox_pin": (220, 110, 0),  # blue-ish
        "ground": (200, 0, 200),       # purple
        "plus_node": (0, 0, 230),      # red
        "terminal": (140, 140, 0),     # teal
    }

    for it in items:
        col = colors.get(it["type"], (0, 180, 0))
        x, y, w, h = it["x"], it["y"], it["w"], it["h"]
        cv2.rectangle(vis, (x, y), (x + w, y + h), col, 2)
        lx, ly, lw, lh = it["label_box"]
        if (lx, ly, lw, lh) != (x, y, w, h):
            cv2.rectangle(vis, (lx, ly), (lx + lw, ly + lh), (0, 220, 220), 1)
        label = it["code"]
        if it["type"] == "ground":
            label = f"({label})"
        elif it["type"] == "plus_node":
            label = f"+{label}"
        tx = x
        ty = max(14, y - 4)
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.48, 1)
        cv2.rectangle(vis, (tx, ty - th - 2), (tx + tw + 3, ty + 2), col, -1)
        cv2.putText(vis, label, (tx + 1, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255), 1, cv2.LINE_AA)

    cv2.imwrite(out_path, vis, [cv2.IMWRITE_JPEG_QUALITY, 90])


def _worker_call(args: Tuple[int, str, Optional[str]]) -> Tuple[int, Dict[str, Any]]:
    page_num, img_dir, debug_dir = args
    return process_page(page_num, img_dir, debug_dir=debug_dir)


def parse_pages(spec: str) -> List[int]:
    if not spec or spec.lower() == "all":
        return list(range(19, 60))
    pages: List[int] = []
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            pages.extend(range(int(a), int(b) + 1))
        elif part:
            pages.append(int(part))
    return sorted(set(pages))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Detect hitboxes on upright VW Golf II wiring diagram pages.")
    parser.add_argument("--pages", default="19-59", help="Comma-separated page numbers or ranges (default: 19-59)")
    parser.add_argument("--img-dir", default=DEFAULT_IMG_DIR, help="Directory with upright page_XX.jpg images")
    parser.add_argument("--legend", default=DEFAULT_LEGEND, help="Path to data/legend_dict.json")
    parser.add_argument("--toc", default=DEFAULT_TOC, help="Path to data/toc.json")
    parser.add_argument("--out", default=DEFAULT_OUT, help="Output JSON path (default: data/hitboxes.json)")
    parser.add_argument("--workers", type=int, default=4, help="Parallel worker processes (default: 4)")
    parser.add_argument("--debug-dir", default=None, help="Optional directory for debug overlay JPEGs")
    parser.add_argument("--no-save", action="store_true", help="Do not write output JSON file")
    args = parser.parse_args()

    pages = parse_pages(args.pages)
    t_start = time.time()
    results: Dict[str, Dict[str, Any]] = {}

    if args.workers <= 1 or len(pages) <= 2:
        ocr = RapidOCR(
            box_thresh=0.20,
            text_score=0.20,
            use_angle_cls=False,
            intra_op_num_threads=4,
            inter_op_num_threads=1,
        )
        bundle = load_dictionaries(args.legend, args.toc)
        for p in pages:
            pnum, pdata = process_page(p, args.img_dir, ocr=ocr, bundle=bundle, debug_dir=args.debug_dir)
            results[str(pnum)] = pdata
    else:
        tasks = [(p, args.img_dir, args.debug_dir) for p in pages]
        with concurrent.futures.ProcessPoolExecutor(
            max_workers=min(args.workers, len(pages)),
            initializer=_init_worker,
            initargs=(args.legend, args.toc),
        ) as ex:
            for pnum, pdata in ex.map(_worker_call, tasks):
                results[str(pnum)] = pdata

    # Sort output keys numerically
    ordered = {str(k): results[str(k)] for k in sorted(int(k) for k in results.keys())}
    total_items = sum(len(v["items"]) for v in ordered.values())
    type_totals: Dict[str, int] = {}
    for v in ordered.values():
        for it in v["items"]:
            type_totals[it["type"]] = type_totals.get(it["type"], 0) + 1

    print(f"\nFinished {len(ordered)} pages in {time.time() - t_start:.1f}s -> {total_items} total hitboxes: {type_totals}")

    if not args.no_save:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(ordered, f, ensure_ascii=False, indent=2)
        print(f"Saved hitboxes to {args.out}")


if __name__ == "__main__":
    main()
