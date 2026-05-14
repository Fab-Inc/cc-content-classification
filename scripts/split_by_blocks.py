import json
import os
from collections.abc import Sequence
from typing import Any, Dict, List, Tuple, Union

import fitz  # PyMuPDF

# Optional: if we want to re-run extraction when JSON is missing
try:
    from extract_blocks import extract_blocks  # type: ignore
except ImportError:
    extract_blocks = None


BlockLike = Union[dict[str, Any], Any]  # dict from JSON or Block dataclass


def _get_block_page(block: BlockLike) -> int:
    return getattr(
        block, "page", block.get("page") if isinstance(block, dict) else block.page
    )


def _get_block_bbox(block: BlockLike) -> tuple[float, float, float, float]:
    bbox = getattr(
        block, "bbox", block.get("bbox") if isinstance(block, dict) else block.bbox
    )
    return tuple(bbox)


def load_blocks(
    base_dir: str,
    pdf_path: str,
    blocks_json_path: str,
) -> list[BlockLike]:
    """
    Load blocks from JSON if available, otherwise (optionally) re-run extraction.

    Returns a list of dict-like blocks with at least: page, bbox, order, text.
    """
    if os.path.exists(blocks_json_path):
        with open(blocks_json_path, encoding="utf-8") as f:
            return json.load(f)

    if extract_blocks is None:
        raise FileNotFoundError(
            f"{blocks_json_path} not found and extract_blocks() is not available."
        )

    abs_pdf_path = os.path.join(base_dir, pdf_path)
    if not os.path.exists(abs_pdf_path):
        raise FileNotFoundError(f"Source PDF not found at {abs_pdf_path}")

    print(f"{blocks_json_path} not found. Extracting blocks from {abs_pdf_path}...")
    blocks = extract_blocks(abs_pdf_path)

    # Normalize to plain dicts so downstream code doesn't care about dataclasses.
    data = [
        {
            "id": getattr(b, "id", None),
            "page": _get_block_page(b),
            "order": getattr(b, "order", i),
            "bbox": list(_get_block_bbox(b)),
            "text": getattr(b, "text", ""),
        }
        for i, b in enumerate(blocks)
    ]

    with open(blocks_json_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    print(f"Blocks saved to {blocks_json_path}")
    return data


def create_cropped_pdf(
    source_pdf: str,
    blocks: Sequence[BlockLike],
    start_index: int,
    end_index: int,
    output_path: str,
    padding: float = 10.0,
) -> None:
    """
    Create a cropped PDF for a logical lesson range defined by block indices.

    - Start Page: crop from blocks[start_index].bbox.y0 (minus padding) to bottom.
    - End Page: crop from top to blocks[end_index].bbox.y1 (plus padding).
    - Middle Pages: full pages.
    - If start and end blocks are on the same page: crop exactly between y0 and y1.

    Safety:
    - Ensures y1 > y0; falls back to full-page crop if the computed height is invalid.
    """
    if start_index < 0 or end_index >= len(blocks):
        raise IndexError("start_index / end_index are out of bounds for blocks list")

    if end_index < start_index:
        raise ValueError("end_index must be >= start_index")

    doc = fitz.open(source_pdf)
    new_doc = fitz.open()

    start_block = blocks[start_index]
    end_block = blocks[end_index]

    start_page_num = _get_block_page(start_block)
    end_page_num = _get_block_page(end_block)

    start_bbox = _get_block_bbox(start_block)
    end_bbox = _get_block_bbox(end_block)

    # y-coordinates for cropping
    # bbox is (x0, y0, x1, y1)
    start_y0 = float(start_bbox[1])  # top of start block
    end_y1 = float(end_bbox[3])  # bottom of end block

    def _safe_clip(
        page,
        y0: float,
        y1: float,
        allow_full_fallback: bool = True,
    ) -> fitz.Rect:
        """Compute a safe vertical clip rect for a page."""
        rect = page.rect
        height = rect.height

        # Apply padding and clamp to page bounds
        _y0 = max(y0 - padding, 0.0)
        _y1 = min(y1 + padding, height)

        if _y1 <= _y0:
            if allow_full_fallback:
                # Fall back to full page if crop would be invalid
                print(
                    f"Warning: invalid crop box (y1 <= y0: {_y1} <= {_y0}) on page "
                    f"{page.number}. Falling back to full-page clip."
                )
                return rect
            else:
                raise ValueError(
                    f"Invalid crop box on page {page.number}: y0={_y0}, y1={_y1}"
                )

        return fitz.Rect(rect.x0, _y0, rect.x1, _y1)

    if start_page_num == end_page_num:
        # Single-page lesson: crop only once between the two block positions
        page = doc[start_page_num]
        # For single page, we want from start_y0 to end_y1 only
        clip = _safe_clip(page, start_y0, end_y1, allow_full_fallback=False)

        new_page = new_doc.new_page(width=clip.width, height=clip.height)
        new_page.show_pdf_page(
            new_page.rect,
            doc,
            start_page_num,
            clip=clip,
        )
    else:
        # --- Start Page ---
        start_page = doc[start_page_num]
        start_rect = start_page.rect
        # Start from y0 to bottom of page
        start_clip = _safe_clip(start_page, start_y0, start_rect.y1)

        start_new_page = new_doc.new_page(
            width=start_clip.width, height=start_clip.height
        )
        start_new_page.show_pdf_page(
            start_new_page.rect,
            doc,
            start_page_num,
            clip=start_clip,
        )

        # --- Middle Pages (full pages) ---
        for pno in range(start_page_num + 1, end_page_num):
            mid_page = doc[pno]
            mid_rect = mid_page.rect

            mid_new_page = new_doc.new_page(
                width=mid_rect.width, height=mid_rect.height
            )
            mid_new_page.show_pdf_page(
                mid_new_page.rect,
                doc,
                pno,
                clip=mid_rect,
            )

        # --- End Page ---
        end_page = doc[end_page_num]
        end_rect = end_page.rect
        # End at y1, starting from top of page
        end_clip = _safe_clip(end_page, end_rect.y0, end_y1)

        end_new_page = new_doc.new_page(width=end_clip.width, height=end_clip.height)
        end_new_page.show_pdf_page(
            end_new_page.rect,
            doc,
            end_page_num,
            clip=end_clip,
        )

    # Ensure output directory exists
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    new_doc.save(output_path)
    new_doc.close()
    doc.close()
    print(f"Created cropped PDF: {output_path}")


def main():
    """
    Demo / validation entrypoint.

    - Loads blocks from blocks_dump.json (or re-runs extraction).
    - Uses a few hardcoded "lesson ranges" (by block index) to produce cropped PDFs.
    """
    base_dir = os.path.dirname(os.path.abspath(__file__))

    # Same default as extract_blocks.py
    rel_pdf_path = "../data/processed/resources/wcedeportal-co-za/MathsGr.8.pdf"
    source_pdf = os.path.join(base_dir, rel_pdf_path)

    if not os.path.exists(source_pdf):
        print(f"Error: source PDF not found at {source_pdf}")
        return

    blocks_json_path = os.path.join(base_dir, "blocks_dump.json")
    blocks = load_blocks(base_dir, rel_pdf_path, blocks_json_path)
    print(f"Loaded {len(blocks)} blocks.")

    # ------------------------------------------------------------------
    # Hardcoded / simulated lesson ranges (by block *index* in blocks[]).
    #
    # These are not semantically perfect; they just demonstrate splitting.
    # Adjust indices as needed based on inspection of blocks_dump.json.
    # ------------------------------------------------------------------
    LESSON_RANGES = [
        # Roughly: first lesson – from the "DATE: ... TOPIC: ..." block onward
        {"name": "lesson_01", "start": 13, "end": 45},
        # Second lesson – some arbitrary following chunk
        {"name": "lesson_02", "start": 46, "end": 80},
        # Third lesson – another chunk
        {"name": "lesson_03", "start": 81, "end": 120},
    ]

    output_dir = os.path.join(base_dir, "lesson_splits")
    os.makedirs(output_dir, exist_ok=True)

    for lesson in LESSON_RANGES:
        name = lesson["name"]
        start_idx = lesson["start"]
        end_idx = lesson["end"]

        if start_idx >= len(blocks):
            print(
                f"Skipping {name}: start index {start_idx} >= len(blocks)={len(blocks)}"
            )
            continue

        if end_idx >= len(blocks):
            print(
                f"Adjusting {name} end index from {end_idx} to last block "
                f"{len(blocks) - 1}"
            )
            end_idx = len(blocks) - 1

        out_path = os.path.join(output_dir, f"{name}.pdf")
        print(f"Creating {name}: blocks[{start_idx}] → blocks[{end_idx}]")
        create_cropped_pdf(source_pdf, blocks, start_idx, end_idx, out_path)


if __name__ == "__main__":
    main()
