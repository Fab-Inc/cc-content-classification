"""Content processing functions for matching and classification."""

import json
import re
from functools import reduce
from pathlib import Path
from urllib.parse import urlparse
from zipfile import ZipFile

from cloudpathlib import AzureBlobClient, CloudPath
from rapidfuzz.fuzz import partial_ratio

# Default extensions to include (without dots)
DEFAULT_EXTENSIONS: tuple[str, ...] = ("pdf", "docx", "txt")

# Default archive extensions that can be unpacked (configurable)
DEFAULT_ARCHIVE_EXTENSIONS: tuple[str, ...] = ("zip",)


def clean_path(path: str) -> str:
    """Remove list indices like [0] from a path string."""
    return re.sub(r"\[\d+\]", "", path)


def partial_ratio_with_min_length(category: str, text: str) -> float:
    """Compute partial ratio with length penalty for short texts.

    Uses rapidfuzz partial_ratio but penalizes matches where the target text
    is shorter than the category. This prevents false positives like
    partial_ratio("lesson plan", "lp") returning a high score.

    Args:
        category: The category string to match (e.g., "lesson plan")
        text: The target text to match against

    Returns:
        Adjusted score (0-100) where short texts are penalized
    """
    cat_lower = category.lower()
    text_lower = text.lower()

    raw_score = partial_ratio(cat_lower, text_lower)

    # Penalize if text is shorter than category
    len_ratio = min(1.0, len(text_lower) / len(cat_lower))
    return raw_score * len_ratio


def _extract_urls_from_value(value):
    """Extract URLs from a value that may be string, dict, or list.

    Args:
        value: Can be a string URL, dict w/ "url"/"resourceUrl" key, list

    Returns:
        List of extracted URLs
    """
    url_keys = ("url", "resourceUrl")
    urls = []
    if isinstance(value, str) and value:
        urls.append(value)
    elif isinstance(value, dict):
        for key in url_keys:
            if key in value:
                urls.append(value[key])
                break
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                for key in url_keys:
                    if key in item:
                        urls.append(item[key])
                        break
    return urls


def get_storage_url(content):
    """Extract storage URLs from content object.

    Uses pattern matching to find URL fields:
    - Any key starting with "storage" or "resource" where value contains URLs
    - resources array with resourceUrl fields
    """
    urls = []

    if "storageResourceFileFailed" in content and content["storageResourceFileFailed"]:
        return [None]

    # Pattern-based extraction: any key starting with "storage" or "resource"
    for key, value in content.items():
        key_lower = key.lower()
        if key_lower.startswith(("storage", "resource")):
            # Skip "Failed" flag fields, "resources" (handled separately),
            # and "Type" fields (e.g., resourceType contains "pdf" not a URL)
            if key_lower.endswith(("failed", "type")) or key == "resources":
                continue
            urls.extend(_extract_urls_from_value(value))

    # Check resources array (nested structure)
    if "resources" in content and isinstance(content["resources"], list):
        for resource in content["resources"]:
            if isinstance(resource, dict) and "content" in resource:
                for entry in resource["content"]:
                    if isinstance(entry, dict) and "resourceUrl" in entry:
                        urls.append(entry["resourceUrl"])

    return urls if urls else [None]


def unpack_dict_and_match(
    cur_obj, base_str, ratio_threshold=95, match_func=None
) -> tuple[int, str | None]:
    """Recursively search for first string value matching base_str.

    Args:
        cur_obj: The object to search (dict, list, or scalar)
        base_str: The string to match against (category)
        ratio_threshold: Minimum fuzzy match score (0-100)
        match_func: Function to use for fuzzy matching (category, text) -> score.
            Defaults to partial_ratio_with_min_length.

    Returns:
        Tuple of (match_ratio, matched_string)
    """
    if match_func is None:
        match_func = partial_ratio_with_min_length
    if isinstance(cur_obj, dict):
        for v in cur_obj.values():
            ratio, obj = unpack_dict_and_match(v, base_str, ratio_threshold, match_func)
            if ratio > ratio_threshold:
                return ratio, obj

    elif isinstance(cur_obj, list):
        for item in cur_obj:
            ratio, obj = unpack_dict_and_match(
                item, base_str, ratio_threshold, match_func
            )
            if ratio > ratio_threshold:
                return ratio, obj

    else:
        if isinstance(cur_obj, str):
            return match_func(base_str, cur_obj.lower()), cur_obj
        else:
            return 0, None

    return 0, None


def get_url_extension(url: str) -> str | None:
    """Extract lowercase file extension from URL (without dot).

    Args:
        url: Resource URL to extract extension from

    Returns:
        Lowercase extension without dot, or None if no extension found
    """
    path = urlparse(url).path.lower()
    suffix = Path(path).suffix
    return suffix.lstrip(".") if suffix else None


def has_allowed_extension(url: str, extensions: tuple[str, ...]) -> bool:
    """Check if URL has one of the allowed extensions.

    Args:
        url: Resource URL to check
        extensions: Tuple of allowed extensions (without dots, lowercase)

    Returns:
        True if URL has one of the allowed extensions
    """
    ext = get_url_extension(url)
    return ext is not None and ext in extensions


def is_archive_url(
    url: str,
    archive_extensions: tuple[str, ...] = DEFAULT_ARCHIVE_EXTENSIONS,
) -> bool:
    """Check if URL points to an archive file.

    Args:
        url: Resource URL to check
        archive_extensions: Tuple of archive extensions (default: ("zip",))

    Returns:
        True if URL points to an archive file
    """
    return has_allowed_extension(url, archive_extensions)


def is_azure_blob_url(url: str) -> bool:
    """Check if URL is an Azure Blob Storage URL.

    Args:
        url: Resource URL to check

    Returns:
        True if URL is from Azure Blob Storage (.blob.core.windows.net)
    """
    return ".blob.core.windows.net/" in url


def list_members_by_extension(
    zip_path: Path,
    extensions: tuple[str, ...],
) -> list[str]:
    """List ZIP members that match the given extensions.

    Args:
        zip_path: Path to the ZIP file
        extensions: Tuple of extensions to include (without dots, lowercase)

    Returns:
        List of member paths matching the extensions
    """
    with ZipFile(zip_path) as zf:
        return [
            m
            for m in zf.namelist()
            if not m.endswith("/")  # Skip directories
            and Path(m).suffix.lower().lstrip(".") in extensions
        ]


def list_all_members(zip_path: Path) -> list[str]:
    """List all non-directory members in a ZIP archive.

    Args:
        zip_path: Path to the ZIP file

    Returns:
        List of all file member paths (excluding directories)
    """
    with ZipFile(zip_path) as zf:
        return [m for m in zf.namelist() if not m.endswith("/")]


def extract_member_safe(zf: ZipFile, member: str, dest_root: Path) -> Path:
    """Safely extract a ZIP member, preventing path traversal attacks.

    Args:
        zf: Open ZipFile object
        member: Member path to extract
        dest_root: Destination directory

    Returns:
        Path to the extracted file

    Raises:
        ValueError: If member path would escape dest_root (zip-slip attack)
    """
    target = (dest_root / member).resolve()

    if not str(target).startswith(str(dest_root.resolve())):
        raise ValueError(f"Unsafe zip member path: {member}")

    zf.extract(member, dest_root)
    return target


def download_resource(
    url: str,
    resource_folder: Path,
    client: AzureBlobClient,
    skip_existing: bool = True,
) -> Path:
    """Download a resource from Azure Blob Storage.

    Args:
        url: Full URL to the resource
        resource_folder: Local folder to download to
        client: Azure Blob Client instance
        skip_existing: Skip download if file already exists

    Returns:
        Path to the downloaded file
    """
    full_path = url.split(".net/")[1]
    cloud_path = CloudPath(
        f"az://{full_path}",
        client=client,
    )
    resource_path = resource_folder / cloud_path.name
    if not (skip_existing and resource_path.exists()):
        cloud_path.download_to(resource_path)
    return resource_path


def find_common_keys(content_dict: dict[str, dict]) -> list[str]:
    """Find keys common to all content objects.

    Args:
        content_dict: Dictionary mapping IDs to content objects

    Returns:
        List of keys present in all content objects
    """
    keys = [set(k.keys()) for k in content_dict.values()]
    common_keys = list(reduce(lambda x, y: x & y, keys))
    return common_keys


def create_metadata_records(
    content_dict: dict[str, dict], common_keys: list[str]
) -> list[dict]:
    """Create metadata records with common keys plus raw JSON.

    Args:
        content_dict: Dictionary mapping IDs to content objects
        common_keys: List of keys to extract

    Returns:
        List of metadata dictionaries
    """
    metadata = [
        {k: v for k, v in content_dict[id].items() if k in common_keys}
        | {"raw": json.dumps(content_dict[id])}
        for id in content_dict.keys()
    ]
    return metadata


def process_jsonl_file(
    jsonl_path: Path,
    base_str_list: list[str],
    ratio_threshold: int = 95,
) -> tuple[dict, dict, dict]:
    """Process a JSONL file to classify and extract content.

    Args:
        jsonl_path: Path to the JSONL file
        base_str_list: List of category strings to match
            (e.g., ["lesson plan", "storybook"])
        ratio_threshold: Fuzzy matching threshold

    Returns:
        Tuple of (verify_class, all_content_dict, flat_content_dict)
    """
    verify_class = {"Unclassed": {}}
    all_content_dict = {}
    flat_content_dict = {}

    with open(jsonl_path, encoding="utf-8") as file:
        content = file.read()
        if not content.strip():
            # Empty file - return empty results
            for base_str in base_str_list:
                verify_class[base_str] = {}
            all_content_dict[jsonl_path.name] = []
            return verify_class, all_content_dict, flat_content_dict
        resource_content = json.loads(content)

    all_content_dict[jsonl_path.name] = resource_content

    for content in resource_content:
        _id = content.get("_id")
        verify_class["Unclassed"][_id] = content

    for base_str in base_str_list:
        verify_class[base_str] = {}
        resource_content = all_content_dict[jsonl_path.name]

        for content in resource_content:
            _id = content.get("_id")
            flat_content_dict[_id] = content

            if _id is None:
                continue

            url = get_storage_url(content)
            ratio, obj = unpack_dict_and_match(content, base_str, ratio_threshold)

            if ratio > ratio_threshold:
                if "content_category" in content:
                    if "duplicate" in content and base_str not in content["duplicate"]:
                        content["duplicate"].append(base_str)
                    else:
                        content["duplicate"] = [base_str]
                    verify_class[base_str].update({_id: (url, obj)})
                else:
                    content["content_category"] = base_str
                    verify_class[base_str].update({_id: (url, obj)})

                if _id in verify_class["Unclassed"]:
                    verify_class["Unclassed"].pop(_id)

    return verify_class, all_content_dict, flat_content_dict
