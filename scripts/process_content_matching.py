"""Process all JSONL files for content matching and classification with downloads.

This script processes all MongoDB export JSONL files in data/databases/ to:
1. Classify content into categories (lesson plan, storybook, textbook)
2. Extract metadata and create structured outputs
3. Download and extract resources from Azure Blob Storage

Usage:
    export AZURE_STORAGE_KEY="your-key"
    uv run python scripts/process_content_matching.py

Environment Variables:
    AZURE_STORAGE_KEY: Required. Azure Storage account key or SAS token.
"""

import os
import sys
from pathlib import Path
from urllib.parse import urlparse
from zipfile import ZipFile

import pandas as pd
from cloudpathlib import AzureBlobClient

from cc_content_classification.content_processing import (
    create_metadata_records,
    download_resource,
    extract_member_safe,
    get_storage_url,
    is_zip_url,
    list_all_members,
    process_jsonl_file,
)

# Configuration
DATA_DIR = Path("data/databases")
OUTPUT_DIR = Path("data/processed")
CATEGORIES = ["lesson plan", "storybook", "textbook"]
THRESHOLD = 95
SKIP_EXISTING_DOWNLOADS = True  # Skip downloading files that already exist locally
DOWNLOAD_CLASSIFIED_ONLY = True  # Only download resources for classified content
COMMON_KEYS = [
    "website",
    "status",
    "__v",
    "_id",
    "title",
    "contentId",
    "url",
    "updatedAt",
    "createdAt",
]


def main():
    """Process all JSONL files with downloads enabled."""
    # Check for Azure credentials
    azure_storage_key = os.getenv("AZURE_STORAGE_KEY")
    if not azure_storage_key:
        print("Error: AZURE_STORAGE_KEY environment variable not set.", file=sys.stderr)
        print("Please set it before running this script.", file=sys.stderr)
        sys.exit(1)

    # Find all JSONL files
    jsonl_files = list(DATA_DIR.glob("*.jsonl"))
    if not jsonl_files:
        print(f"No JSONL files found in {DATA_DIR}")
        sys.exit(1)

    print(f"Found {len(jsonl_files)} JSONL file(s) to process")

    # Create output directory
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Initialize Azure client
    azure_client = AzureBlobClient(
        "https://fabcontentcurationextsa.blob.core.windows.net",
        credential=azure_storage_key,
    )

    # Process each file
    for jsonl_file in jsonl_files:
        print(f"\nProcessing {jsonl_file.name}...")

        # Classify content
        verify_class, all_content_dict, flat_content_dict = process_jsonl_file(
            jsonl_file, CATEGORIES, THRESHOLD
        )

        print(f"  Total documents: {len(flat_content_dict)}")
        print(f"  Unclassified: {len(verify_class['Unclassed'])}")
        for category in CATEGORIES:
            print(f"  {category}: {len(verify_class[category])}")

        # Create and save metadata
        metadata = create_metadata_records(flat_content_dict, COMMON_KEYS)
        output_base = OUTPUT_DIR / jsonl_file.stem
        metadata_df = pd.DataFrame(metadata)
        metadata_parquet = output_base.with_suffix(".metadata.parquet")
        metadata_df.to_parquet(metadata_parquet, engine="pyarrow", index=False)
        print(f"  Saved metadata to {metadata_parquet}")

        # Process URLs and download resources
        urls_data = []
        for _id, content in flat_content_dict.items():
            urls = get_storage_url(content)
            category = content.get("content_category")
            duplicates = content.get("duplicate", [])

            for url in urls:
                if not url:
                    continue

                # Skip download if DOWNLOAD_CLASSIFIED_ONLY is True and content is unclassified
                if DOWNLOAD_CLASSIFIED_ONLY and not category:
                    file_ext = Path(urlparse(url).path).suffix.lower().lstrip(".")
                    urls_data.append(
                        {
                            "_id": _id,
                            "url": url,
                            "is_zip": is_zip_url(url),
                            "file_ext": file_ext or None,
                            "content_category": category,
                            "duplicates": ",".join(duplicates) if duplicates else None,
                            "local_path": None,
                        }
                    )
                    continue

                try:
                    resource_folder = OUTPUT_DIR / "resources" / jsonl_file.stem
                    resource_folder.mkdir(parents=True, exist_ok=True)

                    local_file = download_resource(
                        url,
                        resource_folder,
                        azure_client,
                        skip_existing=SKIP_EXISTING_DOWNLOADS,
                    )

                    if is_zip_url(url):
                        with ZipFile(local_file) as zf:
                            all_members = list_all_members(local_file)

                            extract_dir = resource_folder / str(_id) / local_file.stem
                            extract_dir.mkdir(parents=True, exist_ok=True)

                            for member in all_members:
                                extracted = extract_member_safe(zf, member, extract_dir)

                                try:
                                    rel_path = extracted.relative_to(OUTPUT_DIR)
                                except ValueError:
                                    rel_path = extracted.resolve().relative_to(
                                        OUTPUT_DIR.resolve()
                                    )

                                file_ext = (
                                    Path(member).suffix.lower().lstrip(".") or "unknown"
                                )

                                urls_data.append(
                                    {
                                        "_id": _id,
                                        "url": url,
                                        "is_zip": True,
                                        "file_ext": file_ext,
                                        "content_category": category,
                                        "duplicates": ",".join(duplicates)
                                        if duplicates
                                        else None,
                                        "local_path": str(rel_path),
                                    }
                                )
                    else:
                        try:
                            rel_path = local_file.relative_to(OUTPUT_DIR)
                        except ValueError:
                            rel_path = local_file.resolve().relative_to(
                                OUTPUT_DIR.resolve()
                            )

                        file_ext = Path(urlparse(url).path).suffix.lower().lstrip(".")

                        urls_data.append(
                            {
                                "_id": _id,
                                "url": url,
                                "is_zip": False,
                                "file_ext": file_ext or None,
                                "content_category": category,
                                "duplicates": ",".join(duplicates)
                                if duplicates
                                else None,
                                "local_path": str(rel_path),
                            }
                        )

                except Exception as e:
                    print(f"    Failed to download {url}: {e}")
                    file_ext = Path(urlparse(url).path).suffix.lower().lstrip(".")
                    urls_data.append(
                        {
                            "_id": _id,
                            "url": url,
                            "is_zip": is_zip_url(url),
                            "file_ext": file_ext
                            or ("zip" if is_zip_url(url) else None),
                            "content_category": category,
                            "duplicates": ",".join(duplicates) if duplicates else None,
                            "local_path": None,
                        }
                    )

        # Save URLs
        urls_df = pd.DataFrame(urls_data)
        urls_parquet = output_base.with_suffix(".urls.parquet")
        urls_df.to_parquet(urls_parquet, engine="pyarrow", index=False)
        print(f"  Saved URLs to {urls_parquet}")

    print(f"\nCompleted processing {len(jsonl_files)} file(s)")


if __name__ == "__main__":
    main()
