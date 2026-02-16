"""Object storage utilities for uploading files to cloud storage providers."""

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import TypedDict

from google.cloud import storage
from google.cloud.storage import Bucket
from tqdm import tqdm


class UploadResult(TypedDict):
    """Result of an upload operation."""

    uploaded: tuple[str, ...]
    skipped: tuple[str, ...]
    failed: tuple[tuple[str, str], ...]


class _UploadTask(TypedDict):
    """Internal structure for tracking upload tasks."""

    local_file: Path
    blob_name: str
    relative_path: str


def iter_local_files(local_path: Path) -> Generator[Path, None, None]:
    """Iterate over all files in a directory recursively."""
    if local_path.is_file():
        yield local_path
    elif local_path.is_dir():
        for file_path in local_path.rglob("*"):
            if file_path.is_file():
                yield file_path
    else:
        raise FileNotFoundError(f"Path does not exist: {local_path}")


def get_gcs_client(project: str | None = None) -> storage.Client:
    """Get a Google Cloud Storage client.

    Uses default credentials from environment (GOOGLE_APPLICATION_CREDENTIALS
    or application default credentials).

    Args:
        project: GCP project ID. If not provided, uses GOOGLE_CLOUD_PROJECT
                 environment variable or application default credentials.
    """
    return storage.Client(project=project)


def get_bucket(client: storage.Client, bucket_name: str) -> Bucket:
    """Get a GCS bucket by name."""
    return client.bucket(bucket_name)


def blob_exists(bucket: Bucket, blob_name: str) -> bool:
    """Check if a blob exists in the bucket."""
    blob = bucket.blob(blob_name)
    return blob.exists()


def list_existing_blobs(bucket: Bucket, prefix: str = "") -> set[str]:
    """List all existing blob names in a bucket with a given prefix.

    This is more efficient than individual blob_exists() calls when checking
    multiple files, as it makes a single API call to list all blobs.

    Args:
        bucket: GCS bucket object
        prefix: Optional prefix to filter blobs (e.g., "folder/subfolder/")

    Returns:
        Set of blob names that exist in the bucket with the given prefix
    """
    blobs = bucket.list_blobs(prefix=prefix if prefix else None)
    return {blob.name for blob in blobs}


def upload_file_to_gcs(
    bucket: Bucket,
    local_file: Path,
    blob_name: str,
    overwrite: bool = False,
) -> bool:
    """Upload a single file to GCS.

    Args:
        bucket: GCS bucket object
        local_file: Path to local file to upload
        blob_name: Destination blob name in the bucket
        overwrite: If False, skip files that already exist

    Returns:
        True if file was uploaded, False if skipped
    """
    if not overwrite and blob_exists(bucket, blob_name):
        return False

    blob = bucket.blob(blob_name)
    blob.upload_from_filename(str(local_file))
    return True


def _upload_worker(
    bucket: Bucket,
    task: _UploadTask,
) -> tuple[str, str | None]:
    """Worker function to upload a single file.

    Args:
        bucket: GCS bucket object
        task: Upload task containing file paths

    Returns:
        Tuple of (relative_path, error_message or None if successful)
    """
    try:
        blob = bucket.blob(task["blob_name"])
        blob.upload_from_filename(str(task["local_file"]))
        return (task["relative_path"], None)
    except Exception as e:
        return (task["relative_path"], str(e))


def upload_directory_to_gcs(
    local_path: Path,
    bucket_name: str,
    prefix: str = "",
    overwrite: bool = False,
    project: str | None = None,
    client: storage.Client | None = None,
    show_progress: bool = False,
    skip_extensions: tuple[str, ...] | None = None,
    include_extensions: tuple[str, ...] | None = None,
    max_workers: int = 1,
) -> UploadResult:
    """Upload a directory or file to GCS with optional concurrent uploads.

    Args:
        local_path: Path to local directory or file to upload
        bucket_name: Name of the GCS bucket
        prefix: Optional prefix (folder path) in the bucket
        overwrite: If False, skip files that already exist
        project: GCP project ID (required if not set in environment)
        client: Optional GCS client (creates new one if not provided)
        show_progress: If True, display a progress bar
        skip_extensions: File extensions to skip (e.g., (".zip", ".tar"))
        include_extensions: If provided, only upload files with these extensions
            (without dots, e.g., ("pdf", "docx"))
        max_workers: Number of concurrent upload threads (default 1 for sequential)

    Returns:
        UploadResult with:
            - uploaded: tuple of successfully uploaded filenames
            - skipped: tuple of skipped filenames (already exist or filtered)
            - failed: tuple of (filename, error_message) for failed uploads
    """
    if client is None:
        client = get_gcs_client(project=project)

    bucket = get_bucket(client, bucket_name)

    uploaded: list[str] = []
    skipped: list[str] = []
    failed: list[tuple[str, str]] = []

    base_path = (
        local_path.resolve() if local_path.is_dir() else local_path.resolve().parent
    )

    files = list(iter_local_files(local_path))

    # Build upload tasks and filter by extension
    tasks: list[_UploadTask] = []
    for file_path in files:
        ext = file_path.suffix.lower().lstrip(".")

        relative_path = file_path.resolve().relative_to(base_path)
        relative_posix = relative_path.as_posix()

        # Skip files with filtered extensions
        if skip_extensions and file_path.suffix.lower() in skip_extensions:
            skipped.append(relative_posix)
            continue

        # Skip if include list specified and extension not in it
        if include_extensions and ext not in include_extensions:
            skipped.append(relative_posix)
            continue

        if prefix:
            blob_name = f"{prefix.rstrip('/')}/{relative_posix}"
        else:
            blob_name = relative_posix

        tasks.append(
            {
                "local_file": file_path,
                "blob_name": blob_name,
                "relative_path": relative_posix,
            }
        )

    # If not overwriting, batch-check which blobs exist to skip them
    if not overwrite and tasks:
        existing_blobs = list_existing_blobs(bucket, prefix)
        tasks_to_upload = []
        for task in tasks:
            if task["blob_name"] in existing_blobs:
                skipped.append(task["relative_path"])
            else:
                tasks_to_upload.append(task)
        tasks = tasks_to_upload

    if not tasks:
        return {
            "uploaded": tuple(uploaded),
            "skipped": tuple(skipped),
            "failed": tuple(failed),
        }

    # Upload files concurrently
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(_upload_worker, bucket, task): task for task in tasks
        }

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
            relative_path, error = future.result()
            if error is None:
                uploaded.append(relative_path)
            else:
                failed.append((relative_path, error))

    return {
        "uploaded": tuple(uploaded),
        "skipped": tuple(skipped),
        "failed": tuple(failed),
    }
