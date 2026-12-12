"""Rotate and export all 41 VW Golf II / Jetta II wiring diagram pages (PDF pages 19-59)
into clean upright JPEG images in assets/pdf_upright/.

Verified visually across all 41 pages:
- Pages 19..32 and 34..59 are rotated 90 deg CCW in the raw PDF extracts -> ROTATE_90_CLOCKWISE
- Page 33 is rotated 90 deg CW in the raw PDF extract -> ROTATE_90_COUNTERCLOCKWISE
"""

import glob
import os
import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT, "assets", "pdf_pages")
DST_DIR = os.path.join(ROOT, "assets", "pdf_upright")
CCW_PAGES = {33}


def main():
    os.makedirs(DST_DIR, exist_ok=True)
    count = 0
    for page_num in range(19, 60):
        matches = glob.glob(os.path.join(SRC_DIR, f"page_{page_num}.*"))
        if len(matches) != 1:
            raise FileNotFoundError(f"Expected 1 source file for page {page_num}, got: {matches}")
        src = matches[0]
        img = cv2.imread(src)
        if img is None:
            raise RuntimeError(f"Failed to read {src}")
        if page_num in CCW_PAGES:
            rot = cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
        else:
            rot = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
        dst = os.path.join(DST_DIR, f"page_{page_num}.jpg")
        ok = cv2.imwrite(dst, rot, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not ok:
            raise RuntimeError(f"Failed to write {dst}")
        count += 1
    print(f"Exported {count} upright pages to {DST_DIR}")


if __name__ == "__main__":
    main()
