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
from cc_content_classification.sftp_processing import (
    SFTPAuthenticationError,
    SFTPConfigurationError,
    SFTPConnectionError,
    get_sftp_config_from_env,
    process_sftp_folder,
    sftp_connection,
)
from cc_content_classification.storage import get_bucket, get_gcs_client
from cc_content_classification.transfer import (
    filter_urls_parquet,
    generate_sts_manifest,
    upload_from_parquet,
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
    download_all: Annotated[
        bool,
        typer.Option(
            "--download-all",
            help="Download all filtered files (not just archives for processing)",
        ),
    ] = False,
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
    downloads and extracts archives from Azure Blob Storage, and outputs
    metadata and URL parquet files.

    By default, only archives (ZIP files) are downloaded and extracted.
    Use --download-all to also download non-archive files.

    Examples:

        # Process a single file (extracts archives only)
        cc-content-classification process-content data/databases/db1.jsonl

        # Process all files (extracts archives only)
        cc-content-classification process-content --all

        # Download ALL filtered files (not just archives)
        cc-content-classification process-content --all --download-all

        # Extract only PDFs from archives (default: pdf, docx, txt)
        cc-content-classification process-content --all --extensions pdf

        # Disable archive processing entirely
        cc-content-classification process-content --all --no-unpack-archives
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
    if unpack_archives or download_all:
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
                # - Archives: download if unpack_archives is True
                # - Non-archives: download only if download_all is True
                is_archive = is_archive_url(url, archive_ext_tuple)
                is_azure = is_azure_blob_url(url)

                if is_archive:
                    # Archives: download for extraction if unpack_archives enabled
                    should_download_url = unpack_archives and is_azure
                elif download_all:
                    # Non-archives: only if download_all flag set
                    has_ext = has_allowed_extension(url, ext_tuple)
                    should_download_url = has_ext and is_azure
                else:
                    should_download_url = False

                if azure_client and should_download_url:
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
        # Ensure consistent nullable string types for columns that may be all None
        if not urls_df.empty:
            for col in ["duplicates", "local_path", "file_ext", "content_category"]:
                if col in urls_df.columns:
                    urls_df[col] = urls_df[col].astype("string")
        urls_parquet = output_base.with_suffix(".urls.parquet")
        urls_df.to_parquet(urls_parquet, engine="pyarrow", index=False)
        typer.echo(f"  Saved URLs to {urls_parquet}")


@app.command()
def process_sftp(
    root_folder: Annotated[
        str,
        typer.Argument(help="Root folder name on SFTP server to process"),
    ],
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
        bool, typer.Option(help="Download files from SFTP server")
    ] = False,
    download_classified_only: Annotated[
        bool,
        typer.Option(help="Only download files that have a category classification"),
    ] = True,
    skip_existing: Annotated[
        bool,
        typer.Option(help="Skip downloading files that already exist locally"),
    ] = False,
    pdf_only: Annotated[
        bool,
        typer.Option(help="Only download PDF files"),
    ] = False,
) -> None:
    """Process files on SFTP server for content classification.

    Lists all files in the specified root folder on the SFTP server,
    classifies them based on file and folder names using fuzzy matching,
    and outputs two parquet files with metadata and URL information.

    Authentication uses environment variables:
    - SFTP_HOST: Server hostname
    - SFTP_PORT: Port (default: 22)
    - SFTP_USER: Username
    - SFTP_PASSWORD or SFTP_KEY_PATH: Authentication method
    """
    try:
        config = get_sftp_config_from_env()
    except SFTPConfigurationError as e:
        typer.echo(f"Configuration error: {e}", err=True)
        raise typer.Exit(code=1)

    output_dir.mkdir(parents=True, exist_ok=True)

    typer.echo(f"Connecting to SFTP server {config['host']}...")
    if download:
        typer.echo(f"Download enabled (classified_only={download_classified_only})")

    try:
        with sftp_connection(config) as sftp:
            typer.echo(f"Listing files in {root_folder}...")

            def progress_cb(msg: str) -> None:
                typer.echo(f"    {msg}")

            metadata_records, url_records = process_sftp_folder(
                sftp,
                root_folder,
                config["host"],
                categories,
                threshold,
                download=download,
                output_dir=output_dir if download else None,
                download_classified_only=download_classified_only,
                skip_existing=skip_existing,
                pdf_only=pdf_only,
                progress_callback=progress_cb if download else None,
            )

            typer.echo(f"  Found {len(metadata_records)} files")

            category_counts: dict[str, int] = {"Unclassified": 0}
            for cat in categories:
                category_counts[cat] = 0

            for record in metadata_records:
                cat = record.get("content_category")
                if cat:
                    category_counts[cat] = category_counts.get(cat, 0) + 1
                else:
                    category_counts["Unclassified"] += 1

            typer.echo(f"  Total files: {len(metadata_records)}")
            typer.echo(f"  Unclassified: {category_counts['Unclassified']}")
            for category in categories:
                typer.echo(f"  {category}: {category_counts.get(category, 0)}")

            folder_name = root_folder.rstrip("/").split("/")[-1]
            output_base = output_dir / folder_name

            metadata_df = pd.DataFrame(metadata_records)
            # Ensure consistent nullable string types
            if not metadata_df.empty:
                for col in ["content_category", "matched_text"]:
                    if col in metadata_df.columns:
                        metadata_df[col] = metadata_df[col].astype("string")
            metadata_parquet = output_base.with_suffix(".metadata.parquet")
            metadata_df.to_parquet(metadata_parquet, engine="pyarrow", index=False)
            typer.echo(f"  Saved metadata to {metadata_parquet}")

            urls_df = pd.DataFrame(url_records)
            # Ensure consistent nullable string types for columns that may be all None
            if not urls_df.empty:
                for col in ["duplicates", "local_path", "file_ext", "content_category"]:
                    if col in urls_df.columns:
                        urls_df[col] = urls_df[col].astype("string")
            urls_parquet = output_base.with_suffix(".urls.parquet")
            urls_df.to_parquet(urls_parquet, engine="pyarrow", index=False)
            typer.echo(f"  Saved URLs to {urls_parquet}")

    except SFTPAuthenticationError as e:
        typer.echo(f"Authentication failed: {e}", err=True)
        raise typer.Exit(code=1)
    except SFTPConnectionError as e:
        typer.echo(f"Connection failed: {e}", err=True)
        raise typer.Exit(code=1)


@app.command()
def transfer(
    parquet_files: Annotated[
        list[Path] | None,
        typer.Argument(help="One or more .urls.parquet files to process"),
    ] = None,
    gcs_bucket: Annotated[
        str,
        typer.Option("--gcs-bucket", "-b", help="Target GCS bucket name"),
    ] = ...,
    output_dir: Annotated[
        Path,
        typer.Option(
            "--output-dir", "-o", help="Base directory for resolving local_path"
        ),
    ] = ...,
    parquet_dir: Annotated[
        Path | None,
        typer.Option(
            "--parquet-dir",
            "-d",
            help="Directory containing .urls.parquet files to process",
        ),
    ] = None,
    extensions: Annotated[
        list[str],
        typer.Option("--ext", "-e", help="File extensions to include (without dots)"),
    ] = list(DEFAULT_EXTENSIONS),
    gcs_project: Annotated[
        str | None,
        typer.Option("--gcs-project", help="GCP project ID"),
    ] = None,
    gcs_prefix: Annotated[
        str,
        typer.Option("--gcs-prefix", help="Prefix for uploaded files in GCS"),
    ] = "",
    manifest_only: Annotated[
        bool,
        typer.Option("--manifest-only", help="Only generate manifests, skip upload"),
    ] = False,
    manifest_dir: Annotated[
        Path,
        typer.Option("--manifest-dir", help="Directory for manifest files"),
    ] = Path("./manifests"),
    overwrite: Annotated[
        bool,
        typer.Option("--overwrite", help="Overwrite existing files in GCS"),
    ] = False,
    max_workers: Annotated[
        int,
        typer.Option("--workers", "-w", help="Number of parallel upload workers"),
    ] = 4,
) -> None:
    """Transfer files to GCS and generate STS manifests.

    Reads URLs parquet files and:
    1. Batch uploads local files (where local_path exists) to GCS
    2. Generates STS manifest CSVs for Azure-only URLs (aggregated by container)

    Examples:

        # Process all parquets in a directory
        cc-content-classification transfer \\
            -d data/processed/urls \\
            -b my-bucket \\
            -o data/processed \\
            --manifest-only

        # Process specific files
        cc-content-classification transfer \\
            data/processed/urls/db1.urls.parquet \\
            data/processed/urls/db2.urls.parquet \\
            -b my-bucket \\
            -o data/processed

        # Filter by extension
        cc-content-classification transfer \\
            -d data/processed/urls \\
            -b my-bucket \\
            -o data/processed \\
            -e pdf -e jpg -e png \\
            --manifest-only
    """
    # Resolve input files
    if parquet_dir:
        files_to_process = list(parquet_dir.glob("*.urls.parquet"))
        if not files_to_process:
            typer.echo(f"No .urls.parquet files found in {parquet_dir}", err=True)
            raise typer.Exit(code=1)
    elif parquet_files:
        files_to_process = parquet_files
    else:
        typer.echo("Error: Must specify parquet files or use --parquet-dir", err=True)
        raise typer.Exit(code=1)

    ext_tuple = tuple(ext.lower().lstrip(".") for ext in extensions)

    all_uploaded: list[str] = []
    all_skipped: list[str] = []
    all_failed: list[tuple[str, str]] = []
    # Aggregate azure_only DataFrames for combined manifest generation
    all_azure_only: list[pd.DataFrame] = []

    # Initialize GCS client if uploading
    bucket = None
    if not manifest_only:
        gcs_client = get_gcs_client(project=gcs_project)
        bucket = get_bucket(gcs_client, gcs_bucket)

    typer.echo(f"Processing {len(files_to_process)} parquet file(s)...")

    for parquet_file in files_to_process:
        if not parquet_file.exists():
            typer.echo(f"Warning: {parquet_file} not found, skipping", err=True)
            continue

        typer.echo(f"  {parquet_file.name}")
        df = pd.read_parquet(parquet_file)

        local_files, azure_only = filter_urls_parquet(df, ext_tuple)

        # Batch upload local files
        if not manifest_only and not local_files.empty and bucket is not None:
            result = upload_from_parquet(
                local_files,
                output_dir,
                bucket,
                gcs_prefix,
                overwrite,
                max_workers,
            )
            all_uploaded.extend(result["uploaded"])
            all_skipped.extend(result["skipped"])
            all_failed.extend(result["failed"])
            typer.echo(
                f"    Uploaded: {len(result['uploaded'])}, "
                f"Skipped: {len(result['skipped'])}, "
                f"Failed: {len(result['failed'])}"
            )

        # Collect azure_only URLs for aggregated manifest
        if not azure_only.empty:
            all_azure_only.append(azure_only)
            typer.echo(f"    Azure URLs for manifest: {len(azure_only)}")

    # Generate aggregated manifest (one per container, combining all databases)
    all_manifests: dict[str, Path] = {}
    if all_azure_only:
        combined_azure = pd.concat(all_azure_only, ignore_index=True)
        typer.echo(f"\nGenerating aggregated manifest ({len(combined_azure)} URLs)...")
        all_manifests = generate_sts_manifest(
            combined_azure, manifest_dir, "aggregated"
        )

    # Summary
    typer.echo("\n--- Summary ---")
    if not manifest_only:
        typer.echo(f"Uploaded: {len(all_uploaded)}")
        typer.echo(f"Skipped: {len(all_skipped)}")
        typer.echo(f"Failed: {len(all_failed)}")

        if all_failed:
            typer.echo("\nFailed uploads:")
            for path, error in all_failed[:10]:
                typer.echo(f"  {path}: {error}")
            if len(all_failed) > 10:
                typer.echo(f"  ... and {len(all_failed) - 10} more")

    if all_manifests:
        typer.echo(f"\nManifests generated in {manifest_dir}:")
        for container, path in all_manifests.items():
            typer.echo(f"  {container}: {path}")
        typer.echo("\nSee README for gcloud commands to create STS transfer jobs.")


if __name__ == "__main__":
    app()  # pragma: no cover
