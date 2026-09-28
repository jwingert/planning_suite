"""Share of page height taken by diagrams: diagram_share.py measure.json."""
import json
import sys


def find(o, key):
    if isinstance(o, dict):
        if key in o and isinstance(o[key], dict) and "list" in o[key]:
            return o[key]["list"]
        for v in o.values():
            x = find(v, key)
            if x:
                return x
    return None


r = json.load(open(sys.argv[1]))
nums = r.get("numbers", {})
print({k: nums.get(k) for k in ("visible_words_1280", "page_height_1280_px", "screens_1280")})
lst = nums.get("diagram_list") or find(r, "diagrams")
if lst:
    tot = sum(d.get("h", 0) for d in lst)
    print("diagrams", len(lst), "sum h", tot, "share", round(tot / nums["page_height_1280_px"], 2))
    for d in lst:
        print(d.get("w"), d.get("h"), d.get("title"))
else:
    print("no diagram list; top keys:", list(r.keys()))
