import json
import os
from itertools import combinations


def check_overlaps():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    json_path = os.path.join(base_dir, "blocks_dump.json")

    if not os.path.exists(json_path):
        print("blocks_dump.json not found.")
        return

    with open(json_path) as f:
        blocks = json.load(f)

    # Group by page
    pages = {}
    for b in blocks:
        p = b["page"]
        if p not in pages:
            pages[p] = []
        pages[p].append(b)

    overlap_count = 0

    print(f"Checking {len(blocks)} blocks across {len(pages)} pages for overlaps...")

    for p, page_blocks in sorted(pages.items()):
        # sort by order just in case
        page_blocks.sort(key=lambda x: x["order"])

        for b1, b2 in combinations(page_blocks, 2):
            # Extract bboxes
            x0a, y0a, x1a, y1a = b1["bbox"]
            x0b, y0b, x1b, y1b = b2["bbox"]

            # Check intersection
            # strict inequality < means sharing an edge is NOT overlapping
            intersect_x = max(x0a, x0b) < min(x1a, x1b)
            intersect_y = max(y0a, y0b) < min(y1a, y1b)

            if intersect_x and intersect_y:
                # Calculate intersection area to see if it's trivial (e.g. float precision)
                ix0 = max(x0a, x0b)
                iy0 = max(y0a, y0b)
                ix1 = min(x1a, x1b)
                iy1 = min(y1a, y1b)
                area = (ix1 - ix0) * (iy1 - iy0)

                if area > 1.0:  # Ignore tiny overlaps < 1 sq pixel
                    print(f"Overlap on Page {p}:")
                    print(f"  Block {b1['id']} ({b1['text'][:20]}...): {b1['bbox']}")
                    print(f"  Block {b2['id']} ({b2['text'][:20]}...): {b2['bbox']}")
                    print(f"  Intersection Area: {area:.2f}")
                    overlap_count += 1

    if overlap_count == 0:
        print("No significant overlapping blocks found.")
    else:
        print(f"Found {overlap_count} overlapping pairs.")


if __name__ == "__main__":
    check_overlaps()
