import json
import os
from dataclasses import dataclass
from typing import Any, Dict, List

from dotenv import load_dotenv

# Load environment variables from .env file if present
# Try loading from the sibling directory LLM-evaluations if local .env is missing
base_dir = os.path.dirname(os.path.abspath(__file__))
llm_eval_env = os.path.abspath(os.path.join(base_dir, "../../LLM-evaluations/.env"))

if os.path.exists(llm_eval_env):
    print(f"Loading env from {llm_eval_env}")
    load_dotenv(llm_eval_env)
else:
    load_dotenv()

from fdllm import get_caller
from fdllm.llmtypes import LLMMessage

# Ensure we can load blocks from local modules if needed
try:
    from extract_blocks import Block
except ImportError:

    @dataclass
    class Block:
        id: str
        page: int
        order: int
        bbox: tuple
        text: str


def load_blocks(json_path: str) -> list[dict[str, Any]]:
    if not os.path.exists(json_path):
        raise FileNotFoundError(f"{json_path} not found")

    with open(json_path) as f:
        data = json.load(f)
    return data


def build_prompt(blocks: list[dict[str, Any]]) -> str:
    # Format blocks for the LLM
    # Minimizing tokens: "Index: Text"
    blocks_text = ""
    for b in blocks:
        idx = b.get("order", 0)
        text = b.get("text", "").replace("\n", " ")
        # Limit text length per block to avoid token explosion?
        # For now, let's include full text but strip excess whitespace
        text = " ".join(text.split())
        blocks_text += f"[{idx}] {text}\n"

    system_prompt = """You are an expert curriculum analyzer. Your job is to segment a linear stream of PDF text blocks into distinct lesson plans.

Input Format:
You will receive a list of text blocks. Each block starts with [Index].

Task:
Identify the boundaries of each lesson plan.
A lesson plan typically starts with a clear header (e.g., "Lesson 1", "Topic:", "Week 2", "Day 3") and ends before the next lesson starts.

Rules:
1. Every lesson must be a contiguous range of block indices [start_idx, end_idx].
2. Use ONLY the integer index from the [Index] tag to define boundaries.
3. Ignore "junk" blocks (headers like "Page X of Y") if they appear inside a lesson, but include them in the range if they are physically located between lesson parts.
4. Be conservative: If you are unsure where a lesson ends, assume it continues until the next clear lesson header appears.

Output Format:
Return a strictly valid JSON object containing a list of lessons.
{
  "lessons": [
    {
      "title": "String (The detected title of the lesson)",
      "start_order": Integer (Inclusive start index),
      "end_order": Integer (Inclusive end index)
    },
    ...
  ]
}"""

    full_prompt = f"{system_prompt}\n\nHere are the text blocks:\n{blocks_text}"
    return full_prompt


def predict_lessons(blocks_path: str, output_path: str, model_name: str = "gpt-4o"):
    print(f"Loading blocks from {blocks_path}...")
    blocks = load_blocks(blocks_path)

    print(f"Building prompt for {len(blocks)} blocks...")
    prompt_content = build_prompt(blocks)

    print(f"Calling LLM ({model_name})...")

    # Using fdllm as requested
    caller = get_caller(model_name)
    message = LLMMessage(Role="user", Message=prompt_content)

    # We request JSON mode via response_schema if supported, or just standard call
    # For OpenAI models, fdllm supports response_format={"type": "json_object"} usually via kwargs
    # or we can rely on the prompt. Let's rely on the prompt + standard call first.

    response = caller.call([message])
    content = response.Message

    print("Received response from LLM.")

    # Try to parse JSON from the response
    # The model might return markdown code blocks ```json ... ```
    clean_content = content.strip()
    if clean_content.startswith("```json"):
        clean_content = clean_content.replace("```json", "").replace("```", "")
    elif clean_content.startswith("```"):
        clean_content = clean_content.replace("```", "")

    try:
        data = json.loads(clean_content)

        # Save to file
        with open(output_path, "w") as f:
            json.dump(data, f, indent=2)

        print(f"Saved prediction to {output_path}")

    except json.JSONDecodeError as e:
        print(f"Error parsing JSON response: {e}")
        print(f"Raw response saved to {output_path}.raw")
        with open(output_path + ".raw", "w") as f:
            f.write(content)


def main():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    blocks_path = os.path.join(base_dir, "blocks_dump.json")
    output_path = os.path.join(base_dir, "lesson_segmentation_predicted.json")

    # Use a model that supports large context and is smart enough
    # Assuming "gpt-4o" is available via fdllm configuration
    predict_lessons(blocks_path, output_path, model_name="gpt-4o")


if __name__ == "__main__":
    main()
