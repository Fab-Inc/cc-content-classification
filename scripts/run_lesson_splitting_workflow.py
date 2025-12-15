import json
import math
import os
from collections.abc import Generator
from dataclasses import dataclass
from typing import Any

import fitz  # PyMuPDF
from dotenv import load_dotenv
from fdllm import get_caller, register_models
from fdllm.llmtypes import LLMMessage

# Load environment variables from .env in current or parent directories
load_dotenv()

# -----------------------------------------------------------------------------
# Data Models
# -----------------------------------------------------------------------------


@dataclass
class Block:
    id: str
    page: int
    order: int
    bbox: tuple[float, float, float, float]
    text: str


@dataclass
class OpenLessonState:
    start_order: int
    title: str


@dataclass
class Chunk:
    context_blocks: list[Block]
    target_blocks: list[Block]


# -----------------------------------------------------------------------------
# Text Extraction
# -----------------------------------------------------------------------------


def extract_blocks(pdf_path: str) -> list[Block]:
    """
    Extracts all text blocks from the PDF, sorted by vertical position (reading order).
    """
    if not os.path.exists(pdf_path):
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    doc = fitz.open(pdf_path)
    blocks = []
    global_order = 0

    for page_num, page in enumerate(doc):
        # Get text blocks (type 0)
        page_dict = page.get_text("dict")
        raw_blocks = [b for b in page_dict["blocks"] if b["type"] == 0]

        # Sort by y0, then x0 (reading order)
        # Note: This simple sorting might need adjustment for multi-column layouts,
        # but is usually sufficient for standard lesson plans.
        raw_blocks.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))

        for i, b in enumerate(raw_blocks):
            text_parts = []
            for line in b["lines"]:
                for span in line["spans"]:
                    text_parts.append(span["text"])
                text_parts.append("\n")

            full_text = "".join(text_parts).strip()
            if not full_text:
                continue

            block_id = f"p{page_num}_b{i}"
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


# -----------------------------------------------------------------------------
# Streaming LLM Prediction
# -----------------------------------------------------------------------------


def chunk_blocks(
    blocks: list[Block], target_size: int, context_size: int = 10
) -> Generator[Chunk, None, None]:
    """
    Yields chunks of (context_blocks, target_blocks).
    """
    total = len(blocks)
    for i in range(0, total, target_size):
        # Target range
        end_idx = min(i + target_size, total)
        target = blocks[i:end_idx]

        # Context range (preceding blocks)
        ctx_start = max(0, i - context_size)
        context = blocks[ctx_start:i]

        yield Chunk(context, target)


def build_streaming_prompt(chunk: Chunk, open_lesson: OpenLessonState | None) -> str:
    # Format Context
    context_txt = ""
    if chunk.context_blocks:
        context_txt = "--- PREVIOUS CONTEXT (READ-ONLY) ---\n"
        for b in chunk.context_blocks:
            clean_text = " ".join(b.text.split())
            context_txt += f"[CTX:{b.order}] {clean_text}\n"

    # Format Target
    target_txt = "--- TARGET BLOCKS (LABEL THESE) ---\n"
    for b in chunk.target_blocks:
        clean_text = " ".join(b.text.split())
        target_txt += f"[{b.order}] {clean_text}\n"

    # Format Open Lesson State
    state_txt = "No lesson is currently open."
    if open_lesson:
        state_txt = (
            f"CURRENTLY OPEN LESSON:\n"
            f' - Title: "{open_lesson.title}"\n'
            f" - Started at Index: {open_lesson.start_order}\n"
            f" - Status: Ongoing. You must decide if/when it ends in the target blocks."
        )

    return f"""You are an expert curriculum analyzer segmenting a document into lesson plans.
The document is processed in chunks.

{state_txt}

TASK:
Analyze the "TARGET BLOCKS" below and identify lesson events.
1. If a lesson is currently open, decide if it ends within these blocks.
2. Identify any NEW lessons that start within these blocks.

OUTPUT SCHEMA (JSON):
{{
  "events": [
    {{
      "type": "end_lesson",
      "end_at": <integer_index>
    }},
    {{
      "type": "start_lesson",
      "start_at": <integer_index>,
      "title": "<string>",
      "ends_in_this_chunk": <boolean>,
      "end_at": <integer_index_OR_null>
    }}
  ]
}}

RULES:
- Use ONLY integer indices from the [Index] tags in TARGET BLOCKS.
- Do NOT reference [CTX:...] indices in your events.
- "end_at" is INCLUSIVE (the lesson includes that block).
- If a new lesson starts but does not end in this chunk, set "ends_in_this_chunk": false and "end_at": null.
- If you are unsure if a lesson ends, assume it continues (be conservative).

BLOCKS:
{context_txt}
{target_txt}
"""


def call_llm_for_chunk(prompt: str, model_name: str) -> dict[str, Any]:
    caller = get_caller(model_name)
    message = LLMMessage(Role="user", Message=prompt)

    try:
        # print(f"Calling LLM...")
        response = caller.call([message])
        content = response.Message.strip()

        # Clean JSON markdown
        if content.startswith("```json"):
            content = content[7:]
        if content.startswith("```"):
            content = content.strip("`")

        return json.loads(content.strip())
    except Exception as e:
        print(f"ERROR: LLM call failed or returned invalid JSON: {e}")
        return {"events": []}


def predict_lessons_streaming(
    blocks: list[Block], model_name: str = "gpt-4o", chunk_size: int = 150
) -> dict[str, Any]:
    """
    Orchestrates the stateful streaming prediction.
    """
    open_lesson: OpenLessonState | None = None
    finalized_lessons = []

    # Ensure blocks are sorted
    sorted_blocks = sorted(blocks, key=lambda b: b.order)

    print(
        f"Starting streaming prediction on {len(sorted_blocks)} blocks (Chunk size: {chunk_size})..."
    )

    chunks = list(chunk_blocks(sorted_blocks, target_size=chunk_size))

    for i, chunk in enumerate(chunks):
        print(
            f" Processing Chunk {i + 1}/{len(chunks)} (Indices {chunk.target_blocks[0].order}-{chunk.target_blocks[-1].order})..."
        )

        prompt = build_streaming_prompt(chunk, open_lesson)
        response = call_llm_for_chunk(prompt, model_name)
        events = response.get("events", [])

        for event in events:
            etype = event.get("type")

            if etype == "end_lesson":
                end_at = event.get("end_at")
                if open_lesson:
                    if end_at is not None:
                        finalized_lessons.append(
                            {
                                "title": open_lesson.title,
                                "start_order": open_lesson.start_order,
                                "end_order": end_at,
                            }
                        )
                        print(
                            f"  -> Closed lesson: '{open_lesson.title}' (Ends at {end_at})"
                        )
                        open_lesson = None
                else:
                    print(
                        "  WARNING: Received 'end_lesson' but no lesson was open. Ignoring."
                    )

            elif etype == "start_lesson":
                if open_lesson:
                    # Implicitly close previous one
                    auto_end = event.get("start_at") - 1
                    print(
                        f"  WARNING: New lesson started while '{open_lesson.title}' was open. Auto-closing at {auto_end}."
                    )
                    finalized_lessons.append(
                        {
                            "title": open_lesson.title,
                            "start_order": open_lesson.start_order,
                            "end_order": auto_end,
                        }
                    )
                    open_lesson = None

                title = event.get("title", "Untitled")
                start_at = event.get("start_at")
                ends_here = event.get("ends_in_this_chunk", False)

                if ends_here:
                    end_at = event.get("end_at")
                    finalized_lessons.append(
                        {"title": title, "start_order": start_at, "end_order": end_at}
                    )
                    print(
                        f"  -> Found complete lesson: '{title}' ({start_at}-{end_at})"
                    )
                else:
                    open_lesson = OpenLessonState(start_order=start_at, title=title)
                    print(
                        f"  -> Lesson started (ongoing): '{title}' (Starts at {start_at})"
                    )

    # End of Document Handling
    if open_lesson:
        last_idx = sorted_blocks[-1].order
        print(
            f"End of document reached. Closing open lesson '{open_lesson.title}' at {last_idx}."
        )
        finalized_lessons.append(
            {
                "title": open_lesson.title,
                "start_order": open_lesson.start_order,
                "end_order": last_idx,
            }
        )

    return {"lessons": finalized_lessons}


# -----------------------------------------------------------------------------
# PDF Splitting
# -----------------------------------------------------------------------------


def create_cropped_pdf(
    doc: fitz.Document,
    start_block: Block,
    end_block: Block,
    output_path: str,
    padding: float = 10.0,
):
    new_doc = fitz.open()
    start_page = start_block.page
    end_page = end_block.page

    if start_page >= len(doc) or end_page >= len(doc):
        print(f"Skipping invalid page range {start_page}-{end_page}")
        return

    start_y = start_block.bbox[1]
    end_y = end_block.bbox[3]

    for p_num in range(start_page, end_page + 1):
        src_page = doc[p_num]
        width = src_page.rect.width
        height = src_page.rect.height
        clip_rect = fitz.Rect(0, 0, width, height)

        if p_num == start_page:
            clip_rect.y0 = max(0, start_y - padding)
        if p_num == end_page:
            clip_rect.y1 = min(height, end_y + padding)

        if clip_rect.y1 <= clip_rect.y0:
            # Fallback to full page if clipping is weird
            clip_rect = fitz.Rect(0, 0, width, height)

        # Create new page with appropriate height
        new_page_h = clip_rect.height
        if new_page_h <= 0:
            continue

        new_page = new_doc.new_page(width=width, height=new_page_h)
        new_page.show_pdf_page(new_page.rect, doc, p_num, clip=clip_rect)

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    new_doc.save(output_path)
    new_doc.close()
    print(f"Created: {output_path}")


def split_pdf_by_lessons(
    pdf_path: str, blocks: list[Block], lessons: list[dict[str, Any]], output_dir: str
):
    doc = fitz.open(pdf_path)

    # Create lookup for blocks by order for O(1) access
    blocks_by_order = {b.order: b for b in blocks}

    for i, lesson in enumerate(lessons):
        title = lesson.get("title", f"Lesson_{i + 1}")
        # Sanitize filename
        safe_title = "".join(
            [c if c.isalnum() or c in (" ", "-", "_") else "_" for c in title]
        ).strip()
        filename = f"{i + 1:02d}_{safe_title}.pdf"
        out_path = os.path.join(output_dir, filename)

        s_ord = lesson["start_order"]
        e_ord = lesson["end_order"]

        start_block = blocks_by_order.get(s_ord)
        end_block = blocks_by_order.get(e_ord)

        if start_block and end_block:
            create_cropped_pdf(doc, start_block, end_block, out_path)
        else:
            print(
                f"Warning: Could not find blocks for lesson '{title}' ({s_ord}-{e_ord})"
            )

    doc.close()


# -----------------------------------------------------------------------------
# Main Workflow
# -----------------------------------------------------------------------------


def process_resource(pdf_path: str, base_output_dir: str, model_name: str):
    """
    Runs the splitting workflow for a single PDF resource using a specific LLM model.
    """
    resource_name = os.path.splitext(os.path.basename(pdf_path))[0]
    output_dir = os.path.join(base_output_dir, resource_name, model_name)

    print(f"\n=== Processing Resource: {resource_name} (Model: {model_name}) ===")
    print(f"Input: {pdf_path}")

    print("--- 1. Extracting blocks ---")
    try:
        blocks = extract_blocks(pdf_path)
    except Exception as e:
        print(f"Error extracting blocks: {e}")
        return

    print(f"Extracted {len(blocks)} blocks.")

    print("--- 2. Predicting lesson boundaries with LLM (Streaming) ---")
    # Chunk size set to 150 as requested
    prediction = predict_lessons_streaming(
        blocks, model_name=model_name, chunk_size=150
    )
    lessons = prediction.get("lessons", [])
    print(f"Identified {len(lessons)} lessons.")

    if not lessons:
        print("No lessons found. Skipping splitting.")
        return

    # Enrich lessons with coordinate information for visualization
    blocks_by_order = {b.order: b for b in blocks}
    for lesson in lessons:
        s_ord = lesson.get("start_order")
        e_ord = lesson.get("end_order")

        start_block = blocks_by_order.get(s_ord)
        if start_block:
            lesson["start_page"] = start_block.page
            lesson["start_y"] = start_block.bbox[1]  # Top of the start block

        end_block = blocks_by_order.get(e_ord)
        if end_block:
            lesson["end_page"] = end_block.page
            lesson["end_y"] = end_block.bbox[3]  # Bottom of the end block

    # Save the prediction for debugging
    os.makedirs(output_dir, exist_ok=True)
    debug_json_path = os.path.join(output_dir, "segmentation_debug.json")
    with open(debug_json_path, "w") as f:
        json.dump(prediction, f, indent=2)
    print(f"Saved segmentation debug to {debug_json_path}")

    print("--- 3. Splitting PDF ---")
    split_pdf_by_lessons(pdf_path, blocks, lessons, output_dir)
    print(f"Finished processing {resource_name}.")


def main():
    # Configuration
    base_dir = os.path.dirname(os.path.abspath(__file__))

    # Define the list of resources to process
    # Using path relative to script location to find data
    resource_list = [
        #        os.path.join(base_dir, "../data/processed/resources/pilo-co-za/Gr-2-Maths-LPs-2020-Term-1-WEB.pdf"),
        os.path.join(
            base_dir, "../data/processed/resources/wcedeportal-co-za/MathsGr.8.pdf"
        )
    ]

    # List of models to evaluate
    # You can add more models here, e.g. "gpt-4o-mini", "claude-3-5-sonnet-20240620" (if supported by fdllm config)
    models = [
        "gpt-4.1-mini",
        "gpt-4.1",
    ]

    # Register custom models
    register_models(os.path.join(base_dir, "../custom_models.yaml"))

    split_pdfs_root = os.path.join(base_dir, "../data/processed/split_pdfs")

    for pdf_path in resource_list:
        if os.path.exists(pdf_path):
            for model in models:
                process_resource(pdf_path, split_pdfs_root, model)
        else:
            print(f"Resource not found: {pdf_path}")

    print("\nAll resources processed.")


if __name__ == "__main__":
    main()
