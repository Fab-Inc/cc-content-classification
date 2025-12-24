"""Command-line interface."""

import os
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse
from zipfile import ZipFile

import pandas as pd
import typer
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
from cc_content_classification.sftp_processing import (
    SFTPAuthenticationError,
    SFTPConfigurationError,
    SFTPConnectionError,
    get_sftp_config_from_env,
    process_sftp_folder,
    sftp_connection,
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
) -> None:
    """Upload files to Google Cloud Storage."""
    from cc_content_classification.storage import upload_directory_to_gcs

    if not local_path.exists():
        typer.echo(f"Error: Path does not exist: {local_path}", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Uploading {local_path} to gs://{bucket}/{prefix}")
    typer.echo(f"Overwrite existing: {overwrite}")

    try:
        result = upload_directory_to_gcs(
            local_path=local_path,
            bucket_name=bucket,
            prefix=prefix,
            overwrite=overwrite,
            project=project,
            show_progress=True,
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
) -> None:
    """Process JSONL files for content matching and classification."""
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

        urls_data = []
        for _id, content in flat_content_dict.items():
            urls = get_storage_url(content)
            category = content.get("content_category")
            duplicates = content.get("duplicate", [])

            for url in urls:
                if not url:
                    continue

                if (
                    download
                    and azure_client
                    and not (download_classified_only and not category)
                ):
                    try:
                        resource_folder = output_dir / "resources" / jsonl_file.stem
                        resource_folder.mkdir(parents=True, exist_ok=True)

                        local_file = download_resource(
                            url, resource_folder, azure_client
                        )

                        if is_zip_url(url):
                            with ZipFile(local_file) as zf:
                                all_members = list_all_members(local_file)

                                extract_dir = (
                                    resource_folder / str(_id) / local_file.stem
                                )
                                extract_dir.mkdir(parents=True, exist_ok=True)

                                for member in all_members:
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
                                rel_path = local_file.relative_to(output_dir)
                            except ValueError:
                                rel_path = local_file.resolve().relative_to(
                                    output_dir.resolve()
                                )

                            file_ext = (
                                Path(urlparse(url).path).suffix.lower().lstrip(".")
                            )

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
                        typer.echo(f"    Failed to download {url}: {e}", err=True)
                        file_ext = Path(urlparse(url).path).suffix.lower().lstrip(".")
                        urls_data.append(
                            {
                                "_id": _id,
                                "url": url,
                                "is_zip": is_zip_url(url),
                                "file_ext": file_ext
                                or ("zip" if is_zip_url(url) else None),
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
                            "is_zip": is_zip_url(url),
                            "file_ext": file_ext or None,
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


if __name__ == "__main__":
    app()  # pragma: no cover
