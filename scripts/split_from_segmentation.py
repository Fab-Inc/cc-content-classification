import json
import os
from dataclasses import dataclass
from typing import List, Tuple

import fitz  # PyMuPDF


@dataclass
class Block:
    id: str
    page: int
    order: int
    bbox: tuple[float, float, float, float]
    text: str


def load_blocks(blocks_path: str) -> list[Block]:
    with open(blocks_path) as f:
        data = json.load(f)

    blocks = []
    for b in data:
        blocks.append(
            Block(
                id=b.get("id", f"p{b['page']}_b{b.get('order', 0)}"),
                page=b["page"],
                order=b["order"],
                bbox=tuple(b["bbox"]),
                text=b["text"],
            )
        )
    # Ensure sorted by order
    blocks.sort(key=lambda x: x.order)
    return blocks


def create_cropped_pdf(
    doc, start_block: Block, end_block: Block, output_path: str, padding: float = 10.0
):
    new_doc = fitz.open()

    start_page_num = start_block.page
    end_page_num = end_block.page

    # Validate page numbers
    if start_page_num >= len(doc) or end_page_num >= len(doc):
        print(
            f"Error: Page range {start_page_num}-{end_page_num} out of bounds (doc len: {len(doc)})"
        )
        return

    start_y = start_block.bbox[1]  # Top of start block
    end_y = end_block.bbox[3]  # Bottom of end block
    print(
        f"Processing for {output_path}: from {start_page_num}:{start_y:.0f} to {end_page_num}:{end_y:.0f}"
    )
    for p_num in range(start_page_num, end_page_num + 1):
        src_page = doc[p_num]
        page_width = src_page.rect.width
        page_height = src_page.rect.height

        # Initial full page rect
        clip_rect = fitz.Rect(0, 0, page_width, page_height)

        # Crop top of first page
        if p_num == start_page_num:
            clip_rect.y0 = max(0, start_y - padding)

        # Crop bottom of last page
        if p_num == end_page_num:
            clip_rect.y1 = min(page_height, end_y + padding)

        # Safety check: if y1 <= y0, fallback to full page
        if clip_rect.y1 <= clip_rect.y0:
            print(
                f"Warning: Invalid crop on page {p_num} (y0={clip_rect.y0}, y1={clip_rect.y1}). Using full page."
            )
            clip_rect = fitz.Rect(0, 0, page_width, page_height)

        new_page_height = clip_rect.height
        if new_page_height <= 0:
            continue

        new_page = new_doc.new_page(width=page_width, height=new_page_height)
        new_page.show_pdf_page(new_page.rect, doc, p_num, clip=clip_rect)

    # Ensure output directory exists
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    new_doc.save(output_path)
    new_doc.close()
    print(f"Saved {output_path}")


def main():
    base_dir = os.path.dirname(os.path.abspath(__file__))

    # Paths
    pdf_path = os.path.join(
        base_dir, "../data/processed/resources/wcedeportal-co-za/MathsGr.8.pdf"
    )
    blocks_path = os.path.join(base_dir, "blocks_dump.json")

    # Prefer predicted segmentation if available, else fall back to manual/example
    predicted_path = os.path.join(base_dir, "lesson_segmentation_predicted.json")
    manual_path = os.path.join(base_dir, "../lesson_segmentation.json")

    if os.path.exists(predicted_path):
        segmentation_path = predicted_path
        print(f"Using predicted segmentation: {segmentation_path}")
    else:
        segmentation_path = manual_path
        print(f"Using manual segmentation: {segmentation_path}")

    output_dir = os.path.join(base_dir, "final_split_output_predicted")

    if not os.path.exists(pdf_path):
        print(f"Error: PDF not found at {pdf_path}")
        return
    if not os.path.exists(blocks_path):
        print(
            f"Error: Blocks JSON not found at {blocks_path}. Run extract_blocks.py first."
        )
        return
    if not os.path.exists(segmentation_path):
        print(f"Error: Segmentation JSON not found at {segmentation_path}")
        return

    # Load Data
    doc = fitz.open(pdf_path)
    blocks = load_blocks(blocks_path)

    with open(segmentation_path) as f:
        segmentation = json.load(f)

    print(f"Found {len(segmentation['lessons'])} lessons to split.")

    # Process lessons
    for i, lesson in enumerate(segmentation["lessons"]):
        title = lesson.get("title", f"Lesson_{i + 1}")
        # sanitize filename
        safe_title = "".join(
            [c if c.isalnum() or c in (" ", "-", "_") else "_" for c in title]
        ).strip()
        filename = f"{i + 1:02d}_{safe_title}.pdf"
        output_path = os.path.join(output_dir, filename)

        start_order = lesson["start_order"]
        end_order = lesson["end_order"]

        # Look up blocks by order
        # Assuming blocks list is sorted and contiguous matching the order
        # A robust lookup is better than direct indexing if order might skip
        start_block = next((b for b in blocks if b.order == start_order), None)
        end_block = next((b for b in blocks if b.order == end_order), None)

        print(f"Lesson {title} with {start_block} to {end_block}")
        if not start_block or not end_block:
            print(
                f"Error: Could not find blocks for Lesson {title} (Order {start_order}-{end_order})"
            )
            continue

        print(f"Processing: {title} (Pages {start_block.page}-{end_block.page})")
        create_cropped_pdf(doc, start_block, end_block, output_path)

    doc.close()


if __name__ == "__main__":
    main()
