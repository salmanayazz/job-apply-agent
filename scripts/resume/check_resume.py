#!/usr/bin/env python3
"""Verify a resume PDF is exactly one page and fills enough of it.

Fill = vertical extent of text (top of first line -> bottom of last line)
divided by the usable height (page height minus top+bottom margin).
Uses poppler (pdfinfo / pdftotext), no Python deps.

Usage: check_resume.py resume.pdf [--min 0.85] [--max 1.0] [--margin 36]
Exit code 0 = pass, 1 = fail, 2 = error.
"""
import argparse
import re
import subprocess
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)


def run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"ERROR: {cmd[0]} failed: {e}", file=sys.stderr)
        sys.exit(2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--min", type=float, default=0.85, help="min fill ratio (default 0.85)")
    ap.add_argument("--max", type=float, default=1.0, help="max fill ratio (default 1.0)")
    ap.add_argument("--margin", type=float, default=36.0,
                    help="page margin in pt, top and bottom (default 36 = 0.5in)")
    a = ap.parse_args()

    m = re.search(r"^Pages:\s+(\d+)", run(["pdfinfo", a.pdf]), re.M)
    pages = int(m.group(1)) if m else 0

    bbox = run(["pdftotext", "-bbox", a.pdf, "-"])
    # first page only for fill measurement
    page1 = bbox.split("<page ")[1] if "<page " in bbox else ""
    h = float(re.match(r'width="[\d.]+" height="([\d.]+)"', page1).group(1)) if page1 else 0
    ys = [(float(t), float(b)) for t, b in
          re.findall(r'<word xMin="[\d.]+" yMin="([\d.]+)" xMax="[\d.]+" yMax="([\d.]+)"', page1)]

    problems = []
    if pages != 1:
        problems.append(f"expected 1 page, got {pages}")
    if not ys:
        problems.append("no text found on page 1")
        fill = 0.0
    else:
        top, bottom = min(t for t, _ in ys), max(b for _, b in ys)
        usable = h - 2 * a.margin
        fill = (bottom - top) / usable
        print(f"text spans y={top:.0f}..{bottom:.0f}pt of {h:.0f}pt page "
              f"(usable {usable:.0f}pt, margin {a.margin:.0f}pt)")
        if fill < a.min:
            problems.append(f"fill {fill:.1%} < min {a.min:.0%} (~{(a.min - fill) * usable:.0f}pt of space left)")
        if fill > a.max or bottom > h - a.margin + 0.5:
            problems.append(f"fill {fill:.1%} too full / text runs into bottom margin")

    print(f"pages: {pages}   fill: {fill:.1%}")
    if problems:
        print("FAIL: " + "; ".join(problems))
        sys.exit(1)
    print("PASS")


if __name__ == "__main__":
    main()
