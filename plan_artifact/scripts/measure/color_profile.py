#!/usr/bin/env python3
"""Saturated-pixel share and hue families of page screenshots.

The image is downsampled 3x (nearest), a pixel is "saturated" when HSV s >= 0.35 and v >= 0.35,
saturated pixels go into 24 hue bins of 15 degrees, and a hue family is a circular run
of adjacent bins that each hold >= 2% of the saturated pixels.

    python3 color_profile.py A.png [B.png ...]   ->  JSON {path: {saturated_share, families}}
"""

import colorsys
import json
import sys

from PIL import Image


def color_profile(png):
    """Share of strongly saturated pixels, and the hue families they fall into."""
    img = Image.open(png).convert("RGB")
    img = img.resize((max(1, img.width // 3), max(1, img.height // 3)), Image.NEAREST)
    bins = [0] * 24
    sums = [[0, 0, 0] for _ in range(24)]
    total = saturated = 0
    data = img.tobytes()
    for k in range(0, len(data), 3):
        r, g, b = data[k], data[k + 1], data[k + 2]
        total += 1
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s < 0.35 or v < 0.35:
            continue
        saturated += 1
        i = int(h * 24) % 24
        bins[i] += 1
        sums[i][0] += r
        sums[i][1] += g
        sums[i][2] += b

    # A family is a run of adjacent 15-degree hue bins that each hold >= 2% of
    # the saturated pixels, so one accent's light and dark shades count once.
    keep = [saturated and n / saturated >= 0.02 for n in bins]
    families = []
    if all(keep):
        runs = [list(range(24))]
    else:
        start = keep.index(False)
        runs, run = [], []
        for k in range(24):
            i = (start + k) % 24
            if keep[i]:
                run.append(i)
            elif run:
                runs.append(run)
                run = []
        if run:
            runs.append(run)
    for run in runs:
        n = sum(bins[i] for i in run)
        rgb = [sum(sums[i][c] for i in run) // n for c in range(3)]
        families.append({"hex": "#%02x%02x%02x" % tuple(rgb), "share": round(n / saturated, 3),
                         "hue_deg": [run[0] * 15, (run[-1] + 1) * 15]})
    families.sort(key=lambda f: -f["share"])
    return round(saturated / total, 4) if total else 0.0, families


if __name__ == "__main__":
    out = {}
    for p in sys.argv[1:]:
        share, fams = color_profile(p)
        out[p] = {"saturated_share": share, "families": fams}
    print(json.dumps(out))
