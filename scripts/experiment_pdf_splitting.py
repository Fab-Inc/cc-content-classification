import os
from dataclasses import dataclass

import fitz  # PyMuPDF


# Define the data structure for blocks
@dataclass
class Block:
    id: str  # e.g. "p0_b7"
    page_num: int  # 0-based index
    bbox: tuple  # (x0, y0, x1, y1)
    text: str


def extract_blocks(doc, max_pages=3):
    """
    Extracts text blocks from the first `max_pages` of the document.
    Returns a list of Block objects.
    """
    blocks = []
    print(f"--- Extracting blocks from first {max_pages} pages ---")

    for page_num in range(min(max_pages, len(doc))):
        page = doc[page_num]
        # get_text("dict") returns a dictionary with layout info
        page_dict = page.get_text("dict")

        # Sort blocks on the page by vertical position (y0), then horizontal (x0)
        raw_blocks = page_dict["blocks"]
        text_blocks = []
        for i, b in enumerate(raw_blocks):
            if b["type"] != 0:
                continue
            text_blocks.append((i, b))

        text_blocks.sort(key=lambda item: (item[1]["bbox"][1], item[1]["bbox"][0]))

        for i, b in text_blocks:
            text = ""
            for line in b["lines"]:
                for span in line["spans"]:
                    text += span["text"]
                text += "\n"

            text = text.strip()
            if not text:
                continue

            # Create a unique ID for this block
            block_id = f"p{page_num}_b{i}"

            # Store the block
            blk = Block(
                id=block_id, page_num=page_num, bbox=tuple(b["bbox"]), text=text
            )
            blocks.append(blk)

            # Print a preview of the first few blocks
            if len(blocks) <= 5:
                print(f"Block {block_id}: {blk.bbox} -> {text[:50]}...")

    print(f"--- Extracted {len(blocks)} blocks total ---")
    return blocks


def create_cropped_lesson(doc, start_block, end_block, output_filename):
    """
    Creates a new PDF containing content from start_block to end_block (inclusive).
    Uses mid-page cropping for the start and end pages if necessary.
    """
    print(f"\n--- Creating cropped PDF: {output_filename} ---")
    print(
        f"Start Block: {start_block.id} (Page {start_block.page_num}, y={start_block.bbox[1]:.1f})"
    )
    print(
        f"End Block:   {end_block.id} (Page {end_block.page_num}, y={end_block.bbox[3]:.1f})"
    )

    new_doc = fitz.open()

    start_page_num = start_block.page_num
    end_page_num = end_block.page_num

    # Iterate through the pages involved in this lesson
    for p_num in range(start_page_num, end_page_num + 1):
        src_page = doc[p_num]
        page_width = src_page.rect.width
        page_height = src_page.rect.height

        # Default clip rect covers the whole page
        clip_rect = fitz.Rect(0, 0, page_width, page_height)

        # If this is the START page, we clip the top
        if p_num == start_page_num:
            # We want to start from the top of the start_block
            # So we crop out everything ABOVE start_block.bbox[1]
            # But wait, we want the content FROM start_block downwards.
            # So the top of our crop area is start_block.bbox[1].
            # However, to be safe/clean, we might want a small margin or check if there are headers.
            # For this experiment, let's cut exactly at the block top.
            clip_rect.y0 = max(0, start_block.bbox[1] - 10)  # -10 for small padding

        # If this is the END page, we clip the bottom
        if p_num == end_page_num:
            # We want to end at the bottom of the end_block
            # So the bottom of our crop area is end_block.bbox[3]
            clip_rect.y1 = min(
                page_height, end_block.bbox[3] + 10
            )  # +10 for small padding

        # Create a new page in the destination doc with the height of the clipped area
        # Note: The width remains the same
        new_page_height = clip_rect.height
        if new_page_height <= 0:
            print(f"Warning: Skipping page {p_num} because crop height is <= 0")
            continue

        new_page = new_doc.new_page(width=page_width, height=new_page_height)

        # Draw the source page onto the new page, applying the crop
        # We shift the content up by -clip_rect.y0 so the top of the crop aligns with the top of the new page
        new_page.show_pdf_page(
            new_page.rect,  # fill the new page
            doc,  # source document
            p_num,  # source page number
            clip=clip_rect,  # part of the source page to show
        )

    new_doc.save(output_filename)
    print(f"Saved {output_filename}")
    new_doc.close()


def main():
    input_path = "../data/processed/resources/wcedeportal-co-za/MathsGr.8.pdf"
    # Resolve absolute path for safety
    base_dir = os.path.dirname(os.path.abspath(__file__))
    abs_input_path = os.path.join(base_dir, input_path)

    if not os.path.exists(abs_input_path):
        print(f"Error: File not found at {abs_input_path}")
        return

    doc = fitz.open(abs_input_path)
    print(f"Opened document with {len(doc)} pages.")

    # 1. Extract blocks to demonstrate mapping
    blocks = extract_blocks(doc, max_pages=5)

    if len(blocks) < 5:
        print("Not enough blocks to perform a split test.")
        return

    # 2. Simulate a "Lesson" split
    # Let's pretend the LLM said: "Lesson 1 starts at the 2nd block and ends at the 10th block"
    # Ideally picking blocks that span across pages if possible to test cross-page cropping

    # Find a start block on page 0
    start_block = next(
        (b for b in blocks if b.page_num == 0 and b.bbox[1] > 100), blocks[0]
    )

    # Find an end block on page 1 (or 0 if document is short)
    end_block = next((b for b in blocks if b.page_num == 1), blocks[-1])

    # If we didn't find a block on page 1, just grab a later block on page 0
    if end_block.page_num == 0:
        end_block = blocks[min(len(blocks) - 1, 10)]

    output_pdf = os.path.join(base_dir, "output_test_split.pdf")
    create_cropped_lesson(doc, start_block, end_block, output_pdf)

    doc.close()


if __name__ == "__main__":
    main()
