"""Command-line interface."""

import os
from pathlib import Path
from typing import Annotated
from zipfile import ZipFile

import pandas as pd
import typer
from cloudpathlib import AzureBlobClient

from cc_content_classification.content_processing import (
    DEFAULT_ARCHIVE_EXTENSIONS,
    DEFAULT_EXTENSIONS,
    create_metadata_records,
    download_resource,
    extract_member_safe,
    get_storage_url,
    get_url_extension,
    has_allowed_extension,
    is_archive_url,
    is_azure_blob_url,
    list_members_by_extension,
    process_jsonl_file,
)

app = typer.Typer(chain=True)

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


@app.command()
def upload_gcs(
    local_path: Annotated[
        Path,
        typer.Argument(help="Local directory or file to upload"),
    ],
    bucket: Annotated[
        str,
        typer.Argument(help="GCS bucket name"),
    ],
    prefix: Annotated[
        str,
        typer.Option(help="Prefix (folder path) in the bucket"),
    ] = "",
    overwrite: Annotated[
        bool,
        typer.Option(help="Overwrite existing files in GCS"),
    ] = False,
    project: Annotated[
        str | None,
        typer.Option(help="GCP project ID (uses GOOGLE_CLOUD_PROJECT if not set)"),
    ] = None,
    extensions: Annotated[
        list[str] | None,
        typer.Option(help="Only upload files with these extensions (without dots)"),
    ] = None,
    max_workers: Annotated[
        int,
        typer.Option(help="Number of concurrent upload threads (default: 4)"),
    ] = 4,
) -> None:
    """Upload files to Google Cloud Storage.

    Archives are automatically skipped (they should be deleted after extraction).

    Examples:

        # Upload all files to GCS
        cc-content-classification upload-gcs data/processed my-bucket

        # Upload only PDFs and DOCX files
        cc-content-classification upload-gcs data/processed my-bucket \\
            --extensions pdf --extensions docx

        # Upload with a prefix path in the bucket
        cc-content-classification upload-gcs data/processed my-bucket \\
            --prefix results/2024
    """
    from cc_content_classification.storage import upload_directory_to_gcs

    if not local_path.exists():
        typer.echo(f"Error: Path does not exist: {local_path}", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Uploading {local_path} to gs://{bucket}/{prefix}")
    typer.echo(f"Overwrite existing: {overwrite}")
    typer.echo(f"Concurrent uploads: {max_workers}")

    # Archives are never uploaded (they should be deleted after extraction)
    skip_extensions = tuple(f".{ext}" for ext in DEFAULT_ARCHIVE_EXTENSIONS)
    typer.echo(f"Skipping archive extensions: {skip_extensions}")

    # Convert extensions to tuple if provided
    include_extensions = (
        tuple(ext.lower().lstrip(".") for ext in extensions) if extensions else None
    )
    if include_extensions:
        typer.echo(f"Including only extensions: {include_extensions}")

    try:
        result = upload_directory_to_gcs(
            local_path=local_path,
            bucket_name=bucket,
            prefix=prefix,
            overwrite=overwrite,
            project=project,
            show_progress=True,
            skip_extensions=skip_extensions,
            include_extensions=include_extensions,
            max_workers=max_workers,
        )

        typer.echo("Upload complete:")
        typer.echo(f"  Uploaded: {len(result['uploaded'])}")
        typer.echo(f"  Skipped: {len(result['skipped'])}")
        typer.echo(f"  Failed: {len(result['failed'])}")

        if result["skipped"]:
            typer.echo("\nSkipped files (already exist):")
            for filename in result["skipped"]:
                typer.echo(f"  - {filename}")

        if result["failed"]:
            typer.echo("\nFailed files:")
            for filename, error in result["failed"]:
                typer.echo(f"  - {filename}: {error}")
            raise typer.Exit(code=1)

    except typer.Exit:
        raise
    except Exception as e:
        typer.echo(f"Error uploading to GCS: {e}", err=True)
        raise typer.Exit(code=1)


@app.command()
def process_content(
    jsonl_file: Annotated[
        Path,
        typer.Argument(
            help="Path to JSONL file to process, or use --all to process all files"
        ),
    ] = None,
    all: Annotated[
        bool, typer.Option("--all", help="Process all JSONL files in data directory")
    ] = False,
    data_dir: Annotated[
        Path, typer.Option(help="Directory containing JSONL files")
    ] = Path("data/databases"),
    output_dir: Annotated[
        Path, typer.Option(help="Output directory for processed files")
    ] = Path("data/processed"),
    categories: Annotated[list[str], typer.Option(help="Categories to match")] = [
        "lesson plan",
        "storybook",
        "textbook",
    ],
    threshold: Annotated[
        int, typer.Option(help="Fuzzy matching threshold (0-100)")
    ] = 95,
    download: Annotated[
        bool, typer.Option(help="Download resources from Azure Blob Storage")
    ] = False,
    download_classified_only: Annotated[
        bool,
        typer.Option(help="Only download resources for classified content"),
    ] = True,
    extensions: Annotated[
        list[str],
        typer.Option(help="File extensions to download/extract (without dots)"),
    ] = list(DEFAULT_EXTENSIONS),
    unpack_archives: Annotated[
        bool,
        typer.Option(help="Download and unpack archives, extracting matching files"),
    ] = True,
    archive_extensions: Annotated[
        list[str],
        typer.Option(help="Archive extensions to unpack (without dots)"),
    ] = list(DEFAULT_ARCHIVE_EXTENSIONS),
) -> None:
    """Process JSONL files for content matching and classification.

    Classifies content using fuzzy matching against category keywords,
    optionally downloads resources from Azure Blob Storage, and outputs
    metadata and URL parquet files.

    Examples:

        # Process a single file (no download)
        cc-content-classification process-content data/databases/db1.jsonl

        # Process all files with download enabled
        cc-content-classification process-content --all --download

        # Download only PDFs (default: pdf, docx, txt)
        cc-content-classification process-content --all --download \\
            --extensions pdf

        # Download PDFs and DOCX, also unpack ZIP and 7z archives
        cc-content-classification process-content --all --download \\
            --extensions pdf --extensions docx \\
            --archive-extensions zip --archive-extensions 7z

        # Disable archive unpacking (only download direct files)
        cc-content-classification process-content --all --download \\
            --no-unpack-archives
    """
    if all:
        jsonl_files = list(data_dir.glob("*.jsonl"))
        if not jsonl_files:
            typer.echo(f"No JSONL files found in {data_dir}")
            raise typer.Exit(code=1)
    elif jsonl_file:
        jsonl_files = [jsonl_file]
    else:
        typer.echo("Error: Must specify either a JSONL file or use --all flag")
        raise typer.Exit(code=1)

    output_dir.mkdir(parents=True, exist_ok=True)

    azure_client = None
    if download:
        azure_storage_key = os.getenv("AZURE_STORAGE_KEY")
        if not azure_storage_key:
            typer.echo(
                "Warning: AZURE_STORAGE_KEY not set. Skipping resource downloads.",
                err=True,
            )
        else:
            azure_client = AzureBlobClient(
                "https://fabcontentcurationextsa.blob.core.windows.net",
                credential=azure_storage_key,
            )

    for jsonl_file in jsonl_files:
        typer.echo(f"Processing {jsonl_file.name}...")

        verify_class, all_content_dict, flat_content_dict = process_jsonl_file(
            jsonl_file, categories, threshold
        )

        typer.echo(f"  Total documents: {len(flat_content_dict)}")
        typer.echo(f"  Unclassified: {len(verify_class['Unclassed'])}")
        for category in categories:
            typer.echo(f"  {category}: {len(verify_class[category])}")

        metadata = create_metadata_records(flat_content_dict, COMMON_KEYS)

        output_base = output_dir / jsonl_file.stem
        metadata_df = pd.DataFrame(metadata)
        metadata_parquet = output_base.with_suffix(".metadata.parquet")
        metadata_df.to_parquet(metadata_parquet, engine="pyarrow", index=False)
        typer.echo(f"  Saved metadata to {metadata_parquet}")

        # Convert extensions lists to tuples for consistent use
        ext_tuple = tuple(ext.lower().lstrip(".") for ext in extensions)
        archive_ext_tuple = tuple(ext.lower().lstrip(".") for ext in archive_extensions)

        urls_data = []
        for _id, content in flat_content_dict.items():
            urls = get_storage_url(content)
            category = content.get("content_category")
            duplicates = content.get("duplicate", [])

            for url in urls:
                if not url:
                    continue

                # Check if URL should be downloaded:
                # - Must be an Azure blob URL
                # - If archive: only download if unpack_archives is True
                # - Otherwise: must have an allowed extension
                is_archive = is_archive_url(url, archive_ext_tuple)
                if is_archive:
                    should_download_url = unpack_archives and is_azure_blob_url(url)
                else:
                    should_download_url = has_allowed_extension(
                        url, ext_tuple
                    ) and is_azure_blob_url(url)

                if (
                    download
                    and azure_client
                    and not (download_classified_only and not category)
                    and should_download_url
                ):
                    try:
                        resource_folder = output_dir / "resources" / jsonl_file.stem
                        resource_folder.mkdir(parents=True, exist_ok=True)

                        local_file = download_resource(
                            url, resource_folder, azure_client
                        )

                        if is_archive:
                            with ZipFile(local_file) as zf:
                                # Only extract files with allowed extensions
                                members = list_members_by_extension(
                                    local_file, ext_tuple
                                )

                                if not members:
                                    # No matching files, record URL without local_path
                                    urls_data.append(
                                        {
                                            "_id": _id,
                                            "url": url,
                                            "is_archive": True,
                                            "file_ext": get_url_extension(url) or "zip",
                                            "content_category": category,
                                            "duplicates": ",".join(duplicates)
                                            if duplicates
                                            else None,
                                            "local_path": None,
                                        }
                                    )
                                    # Delete archive after extraction
                                    local_file.unlink()
                                    continue

                                extract_dir = (
                                    resource_folder / str(_id) / local_file.stem
                                )
                                extract_dir.mkdir(parents=True, exist_ok=True)

                                for member in members:
                                    extracted = extract_member_safe(
                                        zf, member, extract_dir
                                    )

                                    rel_path = extracted.resolve().relative_to(
                                        output_dir.resolve()
                                    )

                                    file_ext = (
                                        Path(member).suffix.lower().lstrip(".")
                                        or "unknown"
                                    )

                                    urls_data.append(
                                        {
                                            "_id": _id,
                                            "url": url,
                                            "is_archive": True,
                                            "file_ext": file_ext,
                                            "content_category": category,
                                            "duplicates": ",".join(duplicates)
                                            if duplicates
                                            else None,
                                            "local_path": str(rel_path),
                                        }
                                    )

                            # Delete archive after extraction
                            local_file.unlink()
                        else:
                            try:
                                rel_path = local_file.relative_to(output_dir)
                            except ValueError:
                                rel_path = local_file.resolve().relative_to(
                                    output_dir.resolve()
                                )

                            file_ext = get_url_extension(url)

                            urls_data.append(
                                {
                                    "_id": _id,
                                    "url": url,
                                    "is_archive": False,
                                    "file_ext": file_ext,
                                    "content_category": category,
                                    "duplicates": ",".join(duplicates)
                                    if duplicates
                                    else None,
                                    "local_path": str(rel_path),
                                }
                            )

                    except Exception as e:
                        typer.echo(f"    Failed to download {url}: {e}", err=True)
                        file_ext = get_url_extension(url)
                        urls_data.append(
                            {
                                "_id": _id,
                                "url": url,
                                "is_archive": is_archive,
                                "file_ext": file_ext,
                                "content_category": category,
                                "duplicates": ",".join(duplicates)
                                if duplicates
                                else None,
                                "local_path": None,
                            }
                        )
                else:
                    file_ext = get_url_extension(url)
                    urls_data.append(
                        {
                            "_id": _id,
                            "url": url,
                            "is_archive": is_archive,
                            "file_ext": file_ext,
                            "content_category": category,
                            "duplicates": ",".join(duplicates) if duplicates else None,
                            "local_path": None,
                        }
                    )

        urls_df = pd.DataFrame(urls_data)
        # ensure duplicates is nullable string type
        if not urls_df.empty:
            urls_df["duplicates"] = urls_df["duplicates"].astype("string")
        urls_parquet = output_base.with_suffix(".urls.parquet")
        urls_df.to_parquet(urls_parquet, engine="pyarrow", index=False)
        typer.echo(f"  Saved URLs to {urls_parquet}")


if __name__ == "__main__":
    app()  # pragma: no cover
