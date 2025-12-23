"""Object storage utilities for uploading files to cloud storage providers."""

from collections.abc import Generator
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


def iter_local_files(local_path: Path) -> Generator[Path, None, None]:
    """Iterate over all files in a directory recursively."""
    if local_path.is_file():
        yield local_path
    else:
        for file_path in local_path.rglob("*"):
            if file_path.is_file():
                yield file_path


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


def upload_directory_to_gcs(
    local_path: Path,
    bucket_name: str,
    prefix: str = "",
    overwrite: bool = False,
    project: str | None = None,
    client: storage.Client | None = None,
    show_progress: bool = False,
    skip_extensions: tuple[str, ...] | None = None,
) -> UploadResult:
    """Upload a directory or file to GCS.

    Args:
        local_path: Path to local directory or file to upload
        bucket_name: Name of the GCS bucket
        prefix: Optional prefix (folder path) in the bucket
        overwrite: If False, skip files that already exist
        project: GCP project ID (required if not set in environment)
        client: Optional GCS client (creates new one if not provided)
        show_progress: If True, display a progress bar
        skip_extensions: File extensions to skip (e.g., (".zip", ".tar"))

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

    base_path = local_path if local_path.is_dir() else local_path.parent

    files = list(iter_local_files(local_path))
    file_iter = tqdm(files, desc="Uploading", unit="file") if show_progress else files

    for file_path in file_iter:
        # Skip files with filtered extensions
        if skip_extensions and file_path.suffix.lower() in skip_extensions:
            skipped.append(str(file_path.relative_to(base_path)))
            continue
        relative_path = file_path.relative_to(base_path)
        if prefix:
            blob_name = f"{prefix.rstrip('/')}/{relative_path}"
        else:
            blob_name = str(relative_path)

        try:
            was_uploaded = upload_file_to_gcs(bucket, file_path, blob_name, overwrite)
            if was_uploaded:
                uploaded.append(str(relative_path))
            else:
                skipped.append(str(relative_path))
        except Exception as e:
            failed.append((str(relative_path), str(e)))

    return {
        "uploaded": tuple(uploaded),
        "skipped": tuple(skipped),
        "failed": tuple(failed),
    }
