"""SFTP folder processing for content classification."""

import hashlib
import os
import stat
from collections import deque
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

import paramiko
from rapidfuzz.fuzz import partial_ratio


class SFTPConfig(TypedDict):
    """SFTP connection configuration."""

    host: str
    port: int
    username: str
    password: str | None
    key_path: str | None
    key_passphrase: str | None


@dataclass
class SFTPFile:
    """Represents a file discovered on SFTP server."""

    relative_path: str
    file_name: str
    parent_folders: list[str]
    file_ext: str
    file_id: str


class SFTPConfigurationError(Exception):
    """Raised when SFTP configuration is invalid."""

    pass


class SFTPConnectionError(Exception):
    """Raised when SFTP connection fails."""

    pass


class SFTPAuthenticationError(Exception):
    """Raised when SFTP authentication fails."""

    pass


def get_sftp_config_from_env() -> SFTPConfig:
    """Load SFTP configuration from environment variables.

    Required environment variables:
        SFTP_HOST: SFTP server hostname
        SFTP_USER: SFTP username
        SFTP_PASSWORD or SFTP_KEY_PATH: Authentication method

    Optional environment variables:
        SFTP_PORT: SFTP port (default: 22)
        SFTP_KEY_PASSPHRASE: Passphrase for encrypted private key

    Returns:
        SFTPConfig dict with connection parameters

    Raises:
        SFTPConfigurationError: If required environment variables are missing
    """
    host = os.getenv("SFTP_HOST")
    if not host:
        raise SFTPConfigurationError("SFTP_HOST environment variable is required")

    username = os.getenv("SFTP_USER")
    if not username:
        raise SFTPConfigurationError("SFTP_USER environment variable is required")

    port_str = os.getenv("SFTP_PORT", "22")
    try:
        port = int(port_str)
    except ValueError:
        raise SFTPConfigurationError(f"SFTP_PORT must be an integer, got: {port_str}")

    password = os.getenv("SFTP_PASSWORD")
    key_path = os.getenv("SFTP_KEY_PATH")
    key_passphrase = os.getenv("SFTP_KEY_PASSPHRASE")

    if not password and not key_path:
        raise SFTPConfigurationError(
            "Either SFTP_PASSWORD or SFTP_KEY_PATH environment variable is required"
        )

    return SFTPConfig(
        host=host,
        port=port,
        username=username,
        password=password,
        key_path=key_path,
        key_passphrase=key_passphrase,
    )


@contextmanager
def sftp_connection(config: SFTPConfig) -> Generator[paramiko.SFTPClient, None, None]:
    """Context manager for SFTP connections.

    Ensures proper cleanup of SSH transport and SFTP channel.

    Args:
        config: SFTP connection configuration

    Yields:
        Connected SFTPClient instance

    Raises:
        SFTPAuthenticationError: If authentication fails
        SFTPConnectionError: If connection fails
    """
    transport = None
    sftp = None
    try:
        transport = paramiko.Transport((config["host"], config["port"]))

        if config["key_path"]:
            try:
                key = paramiko.RSAKey.from_private_key_file(
                    config["key_path"], password=config["key_passphrase"]
                )
            except paramiko.ssh_exception.SSHException:
                try:
                    key = paramiko.Ed25519Key.from_private_key_file(
                        config["key_path"], password=config["key_passphrase"]
                    )
                except paramiko.ssh_exception.SSHException:
                    try:
                        key = paramiko.ECDSAKey.from_private_key_file(
                            config["key_path"], password=config["key_passphrase"]
                        )
                    except paramiko.ssh_exception.SSHException:
                        key = paramiko.DSSKey.from_private_key_file(
                            config["key_path"], password=config["key_passphrase"]
                        )
            transport.connect(username=config["username"], pkey=key)
        else:
            transport.connect(username=config["username"], password=config["password"])

        sftp = paramiko.SFTPClient.from_transport(transport)
        yield sftp

    except paramiko.AuthenticationException as e:
        raise SFTPAuthenticationError(f"Authentication failed: {e}")
    except paramiko.SSHException as e:
        raise SFTPConnectionError(f"SSH connection failed: {e}")
    except OSError as e:
        raise SFTPConnectionError(f"Connection failed: {e}")
    finally:
        if sftp:
            sftp.close()
        if transport:
            transport.close()


def generate_file_id(relative_path: str) -> str:
    """Generate MD5 hash ID from relative file path.

    Args:
        relative_path: File path relative to root folder

    Returns:
        32-character hexadecimal MD5 hash
    """
    return hashlib.md5(relative_path.encode()).hexdigest()


def list_files_recursive(
    sftp: paramiko.SFTPClient,
    root_path: str,
) -> Generator[SFTPFile, None, None]:
    """Recursively list all files under root_path.

    Uses iterative traversal with deque to avoid stack overflow on
    deeply nested directories.

    Args:
        sftp: Connected SFTP client
        root_path: Root folder to traverse

    Yields:
        SFTPFile objects for each file found

    Note:
        Directories are traversed but not yielded.
        Handles permission denied errors gracefully by skipping.
    """
    root_path = root_path.rstrip("/")

    stack: deque[tuple[str, list[str]]] = deque([(root_path, [])])

    while stack:
        current_path, parents = stack.pop()

        try:
            entries = sftp.listdir_attr(current_path)
        except OSError:
            continue

        for entry in entries:
            full_path = f"{current_path}/{entry.filename}"

            if stat.S_ISDIR(entry.st_mode):
                new_parents = parents + [entry.filename]
                stack.append((full_path, new_parents))
            else:
                relative_path = full_path[len(root_path) + 1 :]
                file_ext = Path(entry.filename).suffix.lower().lstrip(".") or ""

                yield SFTPFile(
                    relative_path=relative_path,
                    file_name=entry.filename,
                    parent_folders=parents,
                    file_ext=file_ext,
                    file_id=generate_file_id(relative_path),
                )


def build_classification_text(sftp_file: SFTPFile, root_folder: str = "") -> str:
    """Build the text string to use for fuzzy classification.

    Combines root folder name, parent folder names and file name into a single
    lowercase string for matching.

    Args:
        sftp_file: The file to build classification text for
        root_folder: Root folder name (e.g., "african_storybooks")

    Returns:
        Lowercase string combining folder names and file name

    Example:
        For file at "math/grade1/lesson_plan.pdf" in root "african_storybooks":
        Returns "african_storybooks math grade1 lesson_plan.pdf"
    """
    parts = []
    if root_folder:
        parts.append(root_folder)
    parts.extend(sftp_file.parent_folders)
    parts.append(sftp_file.file_name)
    return " ".join(parts).lower()


def classify_sftp_file(
    sftp_file: SFTPFile,
    categories: list[str],
    threshold: int = 95,
    root_folder: str = "",
) -> tuple[str | None, int, str | None, list[str]]:
    """Classify a single file using fuzzy partial matching.

    Uses partial_ratio from rapidfuzz to find substring matches
    between categories and the classification text.

    Args:
        sftp_file: File to classify
        categories: List of category strings to match against
        threshold: Minimum fuzzy match score (0-100)
        root_folder: Root folder name to include in classification text

    Returns:
        Tuple of (category, score, matched_text, duplicate_categories):
        - category: Primary matched category or None
        - score: Match score (0-100), 0 if no match
        - matched_text: The classification text that was matched
        - duplicate_categories: Other categories that also matched
    """
    classification_text = build_classification_text(sftp_file, root_folder)

    primary_category: str | None = None
    primary_score = 0
    matched_text: str | None = None
    duplicates: list[str] = []

    for category in categories:
        cat_lower = category.lower()
        raw_score = partial_ratio(cat_lower, classification_text)

        # Penalize if category is longer than the text (avoid short text false matches)
        # e.g., partial_ratio("lesson plan", "lp") would be high but shouldn't match
        len_ratio = min(1.0, len(classification_text) / len(cat_lower))
        score = raw_score * len_ratio

        if score > threshold:
            if primary_category is None:
                primary_category = category
                primary_score = int(score)
                matched_text = classification_text
            else:
                duplicates.append(category)

    return primary_category, primary_score, matched_text, duplicates


def download_sftp_file(
    sftp: paramiko.SFTPClient,
    remote_path: str,
    local_path: Path,
) -> Path:
    """Download a file from SFTP server.

    Args:
        sftp: Connected SFTP client
        remote_path: Full path to file on SFTP server
        local_path: Local path where file should be saved

    Returns:
        Path to downloaded file

    Raises:
        OSError: If download fails
    """
    local_path.parent.mkdir(parents=True, exist_ok=True)
    sftp.get(remote_path, str(local_path))
    return local_path


def process_sftp_folder(
    sftp: paramiko.SFTPClient,
    root_folder: str,
    host: str,
    categories: list[str],
    threshold: int = 95,
    download: bool = False,
    output_dir: Path | None = None,
    download_classified_only: bool = True,
    skip_existing: bool = False,
    progress_callback: Callable[[str], None] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Process an SFTP folder and return metadata and URL records.

    Args:
        sftp: Connected SFTP client
        root_folder: Root folder name to process
        host: SFTP host for building URL
        categories: Categories for classification
        threshold: Fuzzy matching threshold
        download: Whether to download files
        output_dir: Output directory for downloads (required if download=True)
        download_classified_only: Only download files that have a category
        skip_existing: Skip downloading files that already exist locally
        progress_callback: Optional callback(msg) for progress updates

    Returns:
        Tuple of (metadata_records, url_records) as lists of dicts
    """
    metadata_records: list[dict] = []
    url_records: list[dict] = []

    website = Path(root_folder).name
    root_folder_clean = root_folder.rstrip("/")

    if download and output_dir is None:
        raise ValueError("output_dir is required when download=True")

    files_list = list(list_files_recursive(sftp, root_folder))

    for sftp_file in files_list:
        category, score, matched_text, duplicates = classify_sftp_file(
            sftp_file, categories, threshold, root_folder=website
        )

        metadata_records.append(
            {
                "_id": sftp_file.file_id,
                "website": website,
                "file_path": sftp_file.relative_path,
                "file_name": sftp_file.file_name,
                "parent_folders": ",".join(sftp_file.parent_folders),
                "file_ext": sftp_file.file_ext,
                "content_category": category,
                "match_score": score if category else None,
                "matched_text": matched_text,
            }
        )

        local_path_str: str | None = None

        if download and output_dir:
            should_download = category is not None or not download_classified_only

            if should_download:
                remote_path = f"{root_folder_clean}/{sftp_file.relative_path}"
                resource_dir = output_dir / "resources" / website
                local_file = resource_dir / sftp_file.relative_path

                if skip_existing and local_file.exists():
                    local_path_str = str(local_file.relative_to(output_dir))
                    if progress_callback:
                        progress_callback(f"Skipped (exists): {sftp_file.file_name}")
                else:
                    try:
                        download_sftp_file(sftp, remote_path, local_file)
                        local_path_str = str(local_file.relative_to(output_dir))
                        if progress_callback:
                            progress_callback(f"Downloaded: {sftp_file.file_name}")
                    except OSError as e:
                        if progress_callback:
                            msg = f"Failed to download {sftp_file.file_name}: {e}"
                            progress_callback(msg)

        url_records.append(
            {
                "_id": sftp_file.file_id,
                "url": f"sftp://{host}/{root_folder}/{sftp_file.relative_path}",
                "is_zip": sftp_file.file_ext == "zip",
                "file_ext": sftp_file.file_ext,
                "content_category": category,
                "duplicates": ",".join(duplicates) if duplicates else None,
                "local_path": local_path_str,
            }
        )

    return metadata_records, url_records
