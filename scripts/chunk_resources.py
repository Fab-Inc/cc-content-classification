"""
Chunk and organize PDF resources into category folders.

This script reads a CSV file containing resource metadata, filters PDFs by size,
groups them into chunks per category (max 300 MB per chunk), and organizes them
into a folder structure suitable for the annotation tool.

Requirements:
- Exclude files larger than 50 MB
- Group files into chunks not exceeding 300 MB per category
- Create folder structure: data/resources/{category}/chunk_{id}/
- Generate metadata.csv per chunk with columns: id, category, match, resource_path
"""

import json
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Tuple

import pandas as pd
from tqdm import tqdm

# ============================================================================
# CONFIGURATION
# ============================================================================

INPUT_CSV = "resource_single_url.csv"
OUTPUT_BASE_DIR = Path("../data/resources")
MAX_CHUNK_SIZE_MB = 300
MAX_FILE_SIZE_MB = 50
MAX_CHUNK_SIZE_BYTES = MAX_CHUNK_SIZE_MB * 1024 * 1024  # 314,572,800 bytes
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024  # 52,428,800 bytes

# Slight buffer for safety (use 299 MB as practical limit)
CHUNK_SIZE_BUFFER_BYTES = 1 * 1024 * 1024  # 1 MB buffer
PRACTICAL_CHUNK_LIMIT = MAX_CHUNK_SIZE_BYTES - CHUNK_SIZE_BUFFER_BYTES

# CSV columns
INPUT_COLUMNS = ["id", "category", "match", "file_path"]
OUTPUT_COLUMNS = ["id", "category", "match", "resource_path"]


# ============================================================================
# UTILITY FUNCTIONS
# ============================================================================


def get_file_size(file_path: Path) -> int:
    """Get file size in bytes. Returns 0 if file doesn't exist."""
    try:
        return file_path.stat().st_size
    except (FileNotFoundError, OSError):
        return 0


def is_valid_pdf(file_path: Path, max_size_bytes: int) -> tuple[bool, str]:
    """
    Check if file is a valid PDF within size limits.

    Returns:
        Tuple of (is_valid, reason)
    """
    if not file_path.exists():
        return False, "file_not_found"

    if file_path.suffix.lower() != ".pdf":
        return False, "not_pdf"

    size = get_file_size(file_path)
    if size == 0:
        return False, "empty_file"

    if size > max_size_bytes:
        return False, "too_large"

    return True, "valid"


def format_size(size_bytes: int) -> str:
    """Format bytes to human-readable size."""
    for unit in ["B", "KB", "MB", "GB"]:
        if size_bytes < 1024.0:
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.2f} TB"


def chunk_files_by_size(files: list[dict], max_chunk_size: int) -> list[list[dict]]:
    """
    Group files into chunks using First-Fit Decreasing algorithm.

    Args:
        files: List of dicts with 'size' key
        max_chunk_size: Maximum chunk size in bytes

    Returns:
        List of chunks, where each chunk is a list of file dicts
    """
    # Sort files by size (descending) for better bin packing
    sorted_files = sorted(files, key=lambda x: x["size"], reverse=True)

    chunks = []

    for file in sorted_files:
        # Try to fit file in existing chunk
        placed = False
        for chunk in chunks:
            chunk_size = sum(f["size"] for f in chunk)
            if chunk_size + file["size"] <= max_chunk_size:
                chunk.append(file)
                placed = True
                break

        # If doesn't fit in any existing chunk, create new chunk
        if not placed:
            chunks.append([file])

    return chunks


# ============================================================================
# MAIN PROCESSING
# ============================================================================


def load_and_filter_data(csv_path: Path) -> tuple[pd.DataFrame, dict]:
    """
    Load CSV and filter for valid PDFs within size limits.

    Returns:
        Tuple of (filtered_dataframe, exclusion_stats)
    """
    print(f"Loading data from {csv_path}...")
    df = pd.read_csv(csv_path)

    # Check required columns
    missing_cols = set(INPUT_COLUMNS) - set(df.columns)
    if missing_cols:
        raise ValueError(f"Missing required columns: {missing_cols}")

    print(f"Total resources in CSV: {len(df)}")

    # Convert relative paths to absolute
    script_dir = csv_path.parent
    df["file_path_abs"] = df["file_path"].apply(lambda x: (script_dir / x).resolve())

    # Track exclusions
    exclusions = defaultdict(list)
    valid_rows = []

    print("\nValidating PDF files...")
    for idx, row in tqdm(df.iterrows(), total=len(df), desc="Checking files"):
        file_path = row["file_path_abs"]
        is_valid, reason = is_valid_pdf(file_path, MAX_FILE_SIZE_BYTES)

        if is_valid:
            size = get_file_size(file_path)
            valid_rows.append(
                {
                    "id": row["id"],
                    "category": row["category"],
                    "match": row["match"],
                    "file_path": file_path,
                    "size": size,
                    "original_index": idx,
                }
            )
        else:
            exclusions[reason].append(
                {
                    "id": row["id"],
                    "category": row["category"],
                    "file_path": str(file_path),
                    "reason": reason,
                }
            )

    # Create filtered dataframe
    filtered_df = pd.DataFrame(valid_rows)

    # Print exclusion summary
    print("\n" + "=" * 70)
    print("EXCLUSION SUMMARY")
    print("=" * 70)
    total_excluded = sum(len(items) for items in exclusions.values())
    print(f"Total excluded: {total_excluded}")
    for reason, items in sorted(exclusions.items()):
        print(f"  - {reason}: {len(items)}")
    print(f"Valid PDFs to process: {len(filtered_df)}")
    print("=" * 70 + "\n")

    return filtered_df, dict(exclusions)


def create_chunks_by_category(df: pd.DataFrame) -> dict[str, list[list[dict]]]:
    """
    Group files by category and then chunk by size.

    Returns:
        Dict mapping category -> list of chunks
    """
    print("Creating chunks by category...")
    chunks_by_category = {}

    for category in df["category"].unique():
        category_df = df[df["category"] == category]
        files = category_df.to_dict("records")

        chunks = chunk_files_by_size(files, PRACTICAL_CHUNK_LIMIT)
        chunks_by_category[category] = chunks

        # Print summary for this category
        total_size = sum(f["size"] for f in files)
        print(f"\n{category}:")
        print(f"  Files: {len(files)}")
        print(f"  Total size: {format_size(total_size)}")
        print(f"  Chunks created: {len(chunks)}")
        for i, chunk in enumerate(chunks):
            chunk_size = sum(f["size"] for f in chunk)
            print(f"    Chunk {i}: {len(chunk)} files, {format_size(chunk_size)}")

    return chunks_by_category


def create_folder_structure_and_copy_files(
    chunks_by_category: dict[str, list[list[dict]]],
    output_base: Path,
) -> dict:
    """
    Create folder structure and copy files to chunks.

    Returns:
        Summary statistics
    """
    print("\n" + "=" * 70)
    print("CREATING FOLDER STRUCTURE AND COPYING FILES")
    print("=" * 70 + "\n")

    # Create base output directory
    output_base.mkdir(parents=True, exist_ok=True)

    summary = {
        "total_categories": len(chunks_by_category),
        "total_chunks": 0,
        "total_files_copied": 0,
        "chunk_details": [],
    }

    for category, chunks in chunks_by_category.items():
        # Create category folder (replace spaces with underscores)
        category_folder = output_base / category.replace(" ", "_")
        category_folder.mkdir(exist_ok=True)

        print(f"Processing category: {category}")

        for chunk_idx, chunk in enumerate(chunks):
            # Create chunk folder
            chunk_folder = category_folder / f"chunk_{chunk_idx}"
            chunk_folder.mkdir(exist_ok=True)

            print(f"  Creating chunk_{chunk_idx} ({len(chunk)} files)...")

            # Prepare metadata for CSV
            metadata_rows = []

            # Copy files
            for file_info in tqdm(chunk, desc="    Copying", leave=False):
                src_path = file_info["file_path"]
                dst_path = chunk_folder / src_path.name

                # Copy file
                shutil.copy2(src_path, dst_path)

                # Add to metadata (with just filename for resource_path)
                metadata_rows.append(
                    {
                        "id": file_info["id"],
                        "category": file_info["category"],
                        "match": file_info["match"],
                        "resource_path": src_path.name,  # Just filename
                    }
                )

                summary["total_files_copied"] += 1

            # Write metadata CSV
            metadata_df = pd.DataFrame(metadata_rows, columns=OUTPUT_COLUMNS)
            metadata_csv_path = chunk_folder / "metadata.csv"
            metadata_df.to_csv(metadata_csv_path, index=False)

            # Track chunk details
            chunk_size = sum(f["size"] for f in chunk)
            summary["chunk_details"].append(
                {
                    "category": category,
                    "chunk_id": chunk_idx,
                    "num_files": len(chunk),
                    "total_size_bytes": chunk_size,
                    "total_size_mb": chunk_size / (1024 * 1024),
                    "folder_path": str(chunk_folder),
                }
            )

            summary["total_chunks"] += 1

    return summary


def save_summary_report(
    summary: dict,
    exclusions: dict,
    output_path: Path,
):
    """Save detailed summary report to JSON."""
    report = {
        "configuration": {
            "max_chunk_size_mb": MAX_CHUNK_SIZE_MB,
            "max_file_size_mb": MAX_FILE_SIZE_MB,
            "input_csv": INPUT_CSV,
            "output_directory": str(OUTPUT_BASE_DIR),
        },
        "processing_summary": summary,
        "exclusions": {
            "total_excluded": sum(len(items) for items in exclusions.values()),
            "breakdown": {reason: len(items) for reason, items in exclusions.items()},
            "details": exclusions,
        },
    }

    with open(output_path, "w") as f:
        json.dump(report, f, indent=2)

    print(f"\nDetailed summary saved to: {output_path}")


def main():
    """Main execution function."""
    print("=" * 70)
    print("PDF RESOURCE CHUNKING AND ORGANIZATION")
    print("=" * 70)
    print(f"Max file size: {MAX_FILE_SIZE_MB} MB")
    print(f"Max chunk size: {MAX_CHUNK_SIZE_MB} MB")
    print(f"Output directory: {OUTPUT_BASE_DIR}")
    print("=" * 70 + "\n")

    # Get paths
    script_dir = Path(__file__).parent
    csv_path = script_dir / INPUT_CSV
    output_base = (script_dir / OUTPUT_BASE_DIR).resolve()

    if not csv_path.exists():
        raise FileNotFoundError(f"Input CSV not found: {csv_path}")

    # Step 1: Load and filter data
    filtered_df, exclusions = load_and_filter_data(csv_path)

    if len(filtered_df) == 0:
        print("No valid PDFs found to process!")
        return

    # Step 2: Create chunks by category
    chunks_by_category = create_chunks_by_category(filtered_df)

    # Step 3: Create folder structure and copy files
    summary = create_folder_structure_and_copy_files(chunks_by_category, output_base)

    # Step 4: Save summary report
    summary_path = script_dir / "chunking_summary.json"
    save_summary_report(summary, exclusions, summary_path)

    # Final summary
    print("\n" + "=" * 70)
    print("PROCESSING COMPLETE")
    print("=" * 70)
    print(f"Total categories: {summary['total_categories']}")
    print(f"Total chunks created: {summary['total_chunks']}")
    print(f"Total files copied: {summary['total_files_copied']}")
    print(f"Total files excluded: {sum(len(items) for items in exclusions.values())}")
    print("=" * 70)


if __name__ == "__main__":
    main()
