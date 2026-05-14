import json
import os
from dataclasses import dataclass
from typing import Dict, List, Tuple

import fitz  # PyMuPDF


@dataclass
class Block:
    id: str  # "p{page}_b{index_on_page}"
    page: int  # 0-based
    order: int  # global order across file
    bbox: tuple[float, float, float, float]  # (x0, y0, x1, y1)
    text: str


def extract_blocks(pdf_path: str) -> list[Block]:
    """
    Extracts all text blocks from the PDF, assigning a global order and unique IDs.
    Returns a list of Block objects.
    """
    doc = fitz.open(pdf_path)
    blocks = []
    global_order = 0

    for page_num, page in enumerate(doc):
        # get_text("dict") returns a dictionary with layout info
        # flags=fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_PRESERVE_WHITESPACE
        page_dict = page.get_text("dict")

        # Sort blocks on the page by vertical position (y0), then horizontal (x0)
        # PyMuPDF generally returns them in reading order, but explicit sort is safer
        raw_blocks = page_dict["blocks"]

        # Filter for text blocks only (type 0) and simple validation
        text_blocks = []
        for i, b in enumerate(raw_blocks):
            if b["type"] != 0:  # 0 = text, 1 = image
                continue
            text_blocks.append(
                (i, b)
            )  # keep original index for ID consistency if needed

        # Sort blocks by vertical position (y0), then horizontal (x0)
        # bbox is (x0, y0, x1, y1)
        # We sort the text_blocks list based on the bbox of the block 'b'
        text_blocks.sort(key=lambda item: (item[1]["bbox"][1], item[1]["bbox"][0]))

        for i, (original_idx, b) in enumerate(text_blocks):
            # Extract text from lines and spans
            text_parts = []
            for line in b["lines"]:
                for span in line["spans"]:
                    text_parts.append(span["text"])
                text_parts.append("\n")  # preserve line breaks

            full_text = "".join(text_parts).strip()
            if not full_text:
                continue

            # Create Block object
            block_id = f"p{page_num}_b{original_idx}"

            blk = Block(
                id=block_id,
                page=page_num,
                order=global_order,
                bbox=tuple(b["bbox"]),
                text=full_text,
            )
            blocks.append(blk)
            global_order += 1

    doc.close()
    return blocks


def save_blocks_to_json(blocks: list[Block], output_path: str):
    """
    Saves the list of blocks to a JSON file for inspection/intermediate storage.
    """
    data = [
        {"id": b.id, "page": b.page, "order": b.order, "bbox": b.bbox, "text": b.text}
        for b in blocks
    ]

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def main():
    input_path = "../data/processed/resources/wcedeportal-co-za/MathsGr.8.pdf"
    # Resolve absolute path
    base_dir = os.path.dirname(os.path.abspath(__file__))
    abs_input_path = os.path.join(base_dir, input_path)

    if not os.path.exists(abs_input_path):
        print(f"Error: File not found at {abs_input_path}")
        return

    print(f"Extracting blocks from {abs_input_path}...")
    blocks = extract_blocks(abs_input_path)

    print(f"Extracted {len(blocks)} blocks.")

    # Output to a JSON file in the same directory as the script
    output_json = os.path.join(base_dir, "blocks_dump.json")
    save_blocks_to_json(blocks, output_json)
    print(f"Blocks saved to {output_json}")

    # Print first 5 blocks as preview
    for b in blocks[:5]:
        print(f"[{b.id}] (Page {b.page}): {b.text[:50]}...")


if __name__ == "__main__":
    main()
