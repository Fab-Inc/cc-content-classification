"""Transfer utilities for GCS uploads and STS manifest generation."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict
from urllib.parse import urlparse

import pandas as pd
from tqdm import tqdm

if TYPE_CHECKING:
    from google.cloud.storage import Bucket


class AzureUrlParts(TypedDict):
    """Parsed components of an Azure Blob Storage URL."""

    storage_account: str
    container: str
    blob_path: str


class UploadResult(TypedDict):
    """Result of an upload operation."""

    uploaded: tuple[str, ...]
    skipped: tuple[str, ...]
    failed: tuple[tuple[str, str], ...]


def parse_azure_url(url: str) -> AzureUrlParts | None:
    """Parse Azure Blob Storage URL into components.

    Args:
        url: Full Azure Blob Storage URL

    Returns:
        Parsed components or None if not an Azure URL

    Example:
        https://fabcontentcurationextsa.blob.core.windows.net/geeky-content/path/file.pdf
        -> storage_account: fabcontentcurationextsa
        -> container: geeky-content
        -> blob_path: path/file.pdf
    """
    if ".blob.core.windows.net/" not in url:
        return None

    parsed = urlparse(url)
    storage_account = parsed.netloc.split(".")[0]
    path_parts = parsed.path.lstrip("/").split("/", 1)
    container = path_parts[0]
    blob_path = path_parts[1] if len(path_parts) > 1 else ""

    return {
        "storage_account": storage_account,
        "container": container,
        "blob_path": blob_path,
    }


def filter_urls_parquet(
    df: pd.DataFrame,
    extensions: tuple[str, ...],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split URLs parquet into local files and Azure-only files.

    Args:
        df: URLs parquet DataFrame with columns: url, file_ext, local_path
        extensions: Tuple of allowed extensions (without dots, lowercase)

    Returns:
        Tuple of (local_files_df, azure_only_df)
        - local_files_df: rows with local_path (for batch upload)
        - azure_only_df: rows with Azure URL but no local_path (for STS manifest)
    """
    # Handle empty DataFrame
    if df.empty:
        return df.copy(), df.copy()

    # Filter by extension
    filtered = df[df["file_ext"].isin(extensions)]

    if filtered.empty:
        return filtered.copy(), filtered.copy()

    # Split by local_path presence
    local_files = filtered[filtered["local_path"].notna()].copy()

    azure_only = filtered[
        filtered["local_path"].isna()
        & filtered["url"].str.contains("blob.core.windows.net", na=False)
    ].copy()

    return local_files, azure_only


def generate_sts_manifest(
    df: pd.DataFrame,
    output_dir: Path,
    base_name: str,
) -> dict[str, Path]:
    """Generate STS manifest CSV files grouped by Azure container.

    Args:
        df: DataFrame with Azure URLs (must have 'url' column)
        output_dir: Directory to write manifest files
        base_name: Base name for manifest files

    Returns:
        Dict mapping container name to manifest file path
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    manifests: dict[str, Path] = {}

    # Parse URLs and group by container
    df = df.copy()
    df["_parsed"] = df["url"].apply(parse_azure_url)
    df = df[df["_parsed"].notna()]

    if df.empty:
        return manifests

    df["_container"] = df["_parsed"].apply(lambda x: x["container"])
    df["_blob_path"] = df["_parsed"].apply(lambda x: x["blob_path"])

    for container, group in df.groupby("_container"):
        manifest_path = output_dir / f"{base_name}_{container}_manifest.csv"

        # Write blob paths only (no header) - STS manifest format
        group["_blob_path"].to_csv(manifest_path, index=False, header=False)
        manifests[str(container)] = manifest_path

    return manifests


def generate_gcloud_commands(
    manifests: dict[str, Path],
    gcs_bucket: str,
    gcs_manifest_prefix: str = "manifests",
) -> Iterator[str]:
    """Generate gcloud commands for STS transfers.

    Args:
        manifests: Dict mapping container name to manifest file path
        gcs_bucket: Target GCS bucket
        gcs_manifest_prefix: GCS prefix where manifests will be uploaded

    Yields:
        gcloud command strings for each container
    """
    for container, manifest_path in manifests.items():
        gcs_manifest_uri = (
            f"gs://{gcs_bucket}/{gcs_manifest_prefix}/{manifest_path.name}"
        )

        cmd = f"""# Transfer from Azure container '{container}':
# 1. Upload manifest to GCS:
gcloud storage cp {manifest_path} {gcs_manifest_uri}

# 2. Create transfer job (replace <STORAGE_ACCOUNT> and <AZURE_CREDS_FILE>):
gcloud transfer jobs create \\
    https://<STORAGE_ACCOUNT>.blob.core.windows.net/{container} \\
    gs://{gcs_bucket}/{container} \\
    --manifest={gcs_manifest_uri} \\
    --source-creds-file=<AZURE_CREDS_FILE>
"""
        yield cmd


def upload_from_parquet(
    df: pd.DataFrame,
    base_dir: Path,
    bucket: "Bucket",
    prefix: str = "",
    overwrite: bool = False,
    max_workers: int = 4,
    show_progress: bool = True,
) -> UploadResult:
    """Upload files from parquet local_path entries to GCS.

    Args:
        df: DataFrame with local_path column
        base_dir: Base directory to resolve relative local_path values
        bucket: GCS bucket object
        prefix: Optional prefix for destination paths in GCS
        overwrite: Whether to overwrite existing files in GCS
        max_workers: Number of parallel upload workers
        show_progress: Whether to show progress bar

    Returns:
        UploadResult with uploaded, skipped, and failed files
    """
    uploaded: list[str] = []
    skipped: list[str] = []
    failed: list[tuple[str, str]] = []

    # Build upload tasks
    tasks: list[dict[str, str | Path]] = []
    for _, row in df.iterrows():
        local_path = base_dir / row["local_path"]
        if not local_path.exists():
            failed.append((row["local_path"], "File not found"))
            continue

        if prefix:
            blob_name = f"{prefix.rstrip('/')}/{row['local_path']}"
        else:
            blob_name = row["local_path"]

        tasks.append(
            {
                "local_path": local_path,
                "blob_name": blob_name,
                "relative_path": row["local_path"],
            }
        )

    if not tasks:
        return {
            "uploaded": tuple(uploaded),
            "skipped": tuple(skipped),
            "failed": tuple(failed),
        }

    # Check existing blobs if not overwriting
    if not overwrite:
        existing = {blob.name for blob in bucket.list_blobs(prefix=prefix or None)}
        new_tasks = []
        for task in tasks:
            if task["blob_name"] in existing:
                skipped.append(str(task["relative_path"]))
            else:
                new_tasks.append(task)
        tasks = new_tasks

    if not tasks:
        return {
            "uploaded": tuple(uploaded),
            "skipped": tuple(skipped),
            "failed": tuple(failed),
        }

    # Upload worker function
    def upload_one(task: dict) -> tuple[str, str | None]:
        try:
            blob = bucket.blob(task["blob_name"])
            blob.upload_from_filename(str(task["local_path"]))
            return (str(task["relative_path"]), None)
        except Exception as e:
            return (str(task["relative_path"]), str(e))

    # Upload in parallel
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(upload_one, task): task for task in tasks}

        if show_progress:
            futures_iter = tqdm(
                as_completed(futures),
                total=len(futures),
                desc="Uploading",
                unit="file",
            )
        else:
            futures_iter = as_completed(futures)

        for future in futures_iter:
            path, error = future.result()
            if error:
                failed.append((path, error))
            else:
                uploaded.append(path)

    return {
        "uploaded": tuple(uploaded),
        "skipped": tuple(skipped),
        "failed": tuple(failed),
    }
