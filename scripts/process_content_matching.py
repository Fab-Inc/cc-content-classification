"""Process JSONL files for content matching and classification.

This script processes MongoDB export JSONL files to:
1. Classify content into categories (lesson plan, storybook, textbook)
2. Extract metadata and create structured outputs
3. Download resources from Azure Blob Storage (optional)

Usage:
    python scripts/process_content_matching.py <jsonl_file>
    python scripts/process_content_matching.py --all  # Process all files in data/databases/
"""

import argparse
import os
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
    parser = argparse.ArgumentParser(
        description="Process JSONL files for content matching"
    )
    parser.add_argument(
        "jsonl_file",
        nargs="?",
        type=Path,
        help="Path to JSONL file to process",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Process all JSONL files in data/databases/",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data/databases"),
        help="Directory containing JSONL files (default: data/databases)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/processed"),
        help="Output directory for processed files (default: data/processed)",
    )
    parser.add_argument(
        "--categories",
        nargs="+",
        default=["lesson plan", "storybook", "textbook"],
        help="Categories to match (default: lesson plan, storybook, textbook)",
    )
    parser.add_argument(
        "--threshold",
        type=int,
        default=95,
        help="Fuzzy matching threshold (default: 95)",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download resources from Azure Blob Storage",
    )

    args = parser.parse_args()

    if args.all:
        jsonl_files = list(args.data_dir.glob("*.jsonl"))
        if not jsonl_files:
            print(f"No JSONL files found in {args.data_dir}")
            return
    elif args.jsonl_file:
        jsonl_files = [args.jsonl_file]
    else:
        parser.print_help()
        return

    args.output_dir.mkdir(parents=True, exist_ok=True)

    azure_client = None
    if args.download:
        azure_storage_key = os.getenv("AZURE_STORAGE_KEY")
        if not azure_storage_key:
            print(
                "Warning: AZURE_STORAGE_KEY not set. Skipping resource downloads."
            )
        else:
            azure_client = AzureBlobClient(
                "https://fabcontentcurationextsa.blob.core.windows.net",
                credential=azure_storage_key,
            )

    for jsonl_file in jsonl_files:
        print(f"Processing {jsonl_file.name}...")

        verify_class, all_content_dict, flat_content_dict = process_jsonl_file(
            jsonl_file, args.categories, args.threshold
        )

        print(f"  Total documents: {len(flat_content_dict)}")
        print(f"  Unclassified: {len(verify_class['Unclassed'])}")
        for category in args.categories:
            print(f"  {category}: {len(verify_class[category])}")

        metadata = create_metadata_records(flat_content_dict, COMMON_KEYS)

        output_base = args.output_dir / jsonl_file.stem
        metadata_df = pd.DataFrame(metadata)
        metadata_parquet = output_base.with_suffix(".metadata.parquet")
        metadata_df.to_parquet(metadata_parquet, engine="pyarrow", index=False)
        print(f"  Saved metadata to {metadata_parquet}")

        urls_data = []
        for _id, content in flat_content_dict.items():
            urls = get_storage_url(content)
            category = content.get("content_category")
            duplicates = content.get("duplicate", [])

            for url in urls:
                if not url:
                    continue

                if is_zip_url(url):
                    if args.download and azure_client:
                        try:
                            resource_folder = (
                                args.output_dir / "resources" / jsonl_file.stem
                            )
                            resource_folder.mkdir(parents=True, exist_ok=True)

                            zip_local = download_resource(
                                url, resource_folder, azure_client
                            )

                            with ZipFile(zip_local) as zf:
                                all_members = list_all_members(zip_local)

                                extract_dir = (
                                    resource_folder / str(_id) / zip_local.stem
                                )
                                extract_dir.mkdir(parents=True, exist_ok=True)

                                pdf_found = False
                                pdf_count = 0
                                nonpdf_count = 0

                                for member in all_members:
                                    extracted = extract_member_safe(
                                        zf, member, extract_dir
                                    )

                                    if member.lower().endswith(".pdf"):
                                        pdf_found = True
                                        pdf_count += 1

                                        try:
                                            rel_path = extracted.relative_to(
                                                args.output_dir
                                            )
                                        except ValueError:
                                            rel_path = extracted.resolve().relative_to(
                                                args.output_dir.resolve()
                                            )

                                        urls_data.append(
                                            {
                                                "_id": _id,
                                                "url": url,
                                                "is_zip": True,
                                                "file_ext": "pdf",
                                                "content_category": category,
                                                "duplicates": ",".join(duplicates)
                                                if duplicates
                                                else None,
                                                "local_path": str(rel_path),
                                            }
                                        )
                                    else:
                                        nonpdf_count += 1

                                if not pdf_found:
                                    urls_data.append(
                                        {
                                            "_id": _id,
                                            "url": url,
                                            "is_zip": True,
                                            "file_ext": "zip",
                                            "content_category": category,
                                            "duplicates": ",".join(duplicates)
                                            if duplicates
                                            else None,
                                            "local_path": None,
                                        }
                                    )

                                print(
                                    f"    Extracted {len(all_members)} file(s) from ZIP: "
                                    f"{pdf_count} PDF(s), {nonpdf_count} non-PDF(s)"
                                )

                        except Exception as e:
                            print(f"    Failed to process ZIP {url}: {e}")
                            urls_data.append(
                                {
                                    "_id": _id,
                                    "url": url,
                                    "is_zip": True,
                                    "file_ext": "zip",
                                    "content_category": category,
                                    "duplicates": ",".join(duplicates)
                                    if duplicates
                                    else None,
                                    "local_path": None,
                                }
                            )
                    else:
                        urls_data.append(
                            {
                                "_id": _id,
                                "url": url,
                                "is_zip": True,
                                "file_ext": "zip",
                                "content_category": category,
                                "duplicates": ",".join(duplicates)
                                if duplicates
                                else None,
                                "local_path": None,
                            }
                        )
                else:
                    file_ext = Path(urlparse(url).path).suffix.lower().lstrip(".")

                    urls_data.append(
                        {
                            "_id": _id,
                            "url": url,
                            "is_zip": False,
                            "file_ext": file_ext or None,
                            "content_category": category,
                            "duplicates": ",".join(duplicates) if duplicates else None,
                            "local_path": None,
                        }
                    )

        urls_df = pd.DataFrame(urls_data)
        urls_parquet = output_base.with_suffix(".urls.parquet")
        urls_df.to_parquet(urls_parquet, engine="pyarrow", index=False)
        print(f"  Saved URLs to {urls_parquet}")


if __name__ == "__main__":
    main()
