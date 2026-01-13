"""Unit tests for transfer module."""

from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd

from cc_content_classification.transfer import (
    filter_urls_parquet,
    generate_gcloud_commands,
    generate_sts_manifest,
    parse_azure_url,
    upload_from_parquet,
)


class TestParseAzureUrl:
    """Tests for parse_azure_url function."""

    def test_parses_standard_azure_url(self):
        """Test parsing a standard Azure Blob Storage URL."""
        url = "https://fabcontentcurationextsa.blob.core.windows.net/geeky-content/path/to/file.pdf"

        result = parse_azure_url(url)

        assert result is not None
        assert result["storage_account"] == "fabcontentcurationextsa"
        assert result["container"] == "geeky-content"
        assert result["blob_path"] == "path/to/file.pdf"

    def test_parses_url_with_single_path_segment(self):
        """Test parsing URL with single path segment after container."""
        url = "https://myaccount.blob.core.windows.net/mycontainer/file.pdf"

        result = parse_azure_url(url)

        assert result is not None
        assert result["storage_account"] == "myaccount"
        assert result["container"] == "mycontainer"
        assert result["blob_path"] == "file.pdf"

    def test_parses_url_with_container_only(self):
        """Test parsing URL with only container, no blob path."""
        url = "https://myaccount.blob.core.windows.net/mycontainer/"

        result = parse_azure_url(url)

        assert result is not None
        assert result["storage_account"] == "myaccount"
        assert result["container"] == "mycontainer"
        assert result["blob_path"] == ""

    def test_returns_none_for_non_azure_url(self):
        """Test returns None for non-Azure URLs."""
        url = "https://example.com/path/to/file.pdf"

        result = parse_azure_url(url)

        assert result is None

    def test_returns_none_for_sftp_url(self):
        """Test returns None for SFTP URLs."""
        url = "sftp://server.com/path/to/file.pdf"

        result = parse_azure_url(url)

        assert result is None

    def test_returns_none_for_s3_url(self):
        """Test returns None for S3 URLs."""
        url = "s3://bucket/path/to/file.pdf"

        result = parse_azure_url(url)

        assert result is None


class TestFilterUrlsParquet:
    """Tests for filter_urls_parquet function."""

    def test_filters_by_extension(self):
        """Test filtering DataFrame by extension."""
        df = pd.DataFrame(
            {
                "url": ["http://example.com/a.pdf", "http://example.com/b.docx"],
                "file_ext": ["pdf", "docx"],
                "local_path": [None, None],
            }
        )

        local_files, azure_only = filter_urls_parquet(df, ("pdf",))

        assert len(local_files) == 0
        assert len(azure_only) == 0  # Not Azure URLs

    def test_splits_local_and_azure_only(self):
        """Test splitting into local files and Azure-only."""
        df = pd.DataFrame(
            {
                "url": [
                    "https://account.blob.core.windows.net/container/file1.pdf",
                    "https://account.blob.core.windows.net/container/file2.pdf",
                ],
                "file_ext": ["pdf", "pdf"],
                "local_path": ["resources/file1.pdf", None],
            }
        )

        local_files, azure_only = filter_urls_parquet(df, ("pdf",))

        assert len(local_files) == 1
        assert len(azure_only) == 1
        assert local_files.iloc[0]["local_path"] == "resources/file1.pdf"
        assert pd.isna(azure_only.iloc[0]["local_path"])

    def test_excludes_non_azure_urls_from_azure_only(self):
        """Test that non-Azure URLs without local_path are excluded from azure_only."""
        df = pd.DataFrame(
            {
                "url": [
                    "https://example.com/file.pdf",
                    "https://account.blob.core.windows.net/container/file.pdf",
                ],
                "file_ext": ["pdf", "pdf"],
                "local_path": [None, None],
            }
        )

        local_files, azure_only = filter_urls_parquet(df, ("pdf",))

        assert len(local_files) == 0
        assert len(azure_only) == 1  # Only Azure URL

    def test_empty_dataframe(self):
        """Test handling empty DataFrame."""
        df = pd.DataFrame({"url": [], "file_ext": [], "local_path": []})

        local_files, azure_only = filter_urls_parquet(df, ("pdf",))

        assert len(local_files) == 0
        assert len(azure_only) == 0

    def test_no_matching_extensions(self):
        """Test when no rows match the extensions filter."""
        df = pd.DataFrame(
            {
                "url": ["https://account.blob.core.windows.net/container/file.jpg"],
                "file_ext": ["jpg"],
                "local_path": [None],
            }
        )

        local_files, azure_only = filter_urls_parquet(df, ("pdf", "docx"))

        assert len(local_files) == 0
        assert len(azure_only) == 0


class TestGenerateStsManifest:
    """Tests for generate_sts_manifest function."""

    def test_generates_manifest_csv(self, tmp_path: Path):
        """Test generating a manifest CSV file."""
        df = pd.DataFrame(
            {
                "url": [
                    "https://account.blob.core.windows.net/container/path/file1.pdf",
                    "https://account.blob.core.windows.net/container/path/file2.pdf",
                ]
            }
        )

        manifests = generate_sts_manifest(df, tmp_path, "test_db")

        assert "container" in manifests
        manifest_path = manifests["container"]
        assert manifest_path.exists()

        content = manifest_path.read_text()
        lines = content.strip().split("\n")
        assert len(lines) == 2
        assert "path/file1.pdf" in lines
        assert "path/file2.pdf" in lines

    def test_groups_by_container(self, tmp_path: Path):
        """Test grouping manifests by Azure container."""
        df = pd.DataFrame(
            {
                "url": [
                    "https://account.blob.core.windows.net/container1/file1.pdf",
                    "https://account.blob.core.windows.net/container2/file2.pdf",
                ]
            }
        )

        manifests = generate_sts_manifest(df, tmp_path, "test_db")

        assert len(manifests) == 2
        assert "container1" in manifests
        assert "container2" in manifests

    def test_empty_dataframe_returns_empty_dict(self, tmp_path: Path):
        """Test empty DataFrame returns empty dict."""
        df = pd.DataFrame({"url": []})

        manifests = generate_sts_manifest(df, tmp_path, "test_db")

        assert manifests == {}

    def test_non_azure_urls_filtered_out(self, tmp_path: Path):
        """Test non-Azure URLs are filtered out."""
        df = pd.DataFrame(
            {
                "url": [
                    "https://example.com/file.pdf",
                    "https://account.blob.core.windows.net/container/file.pdf",
                ]
            }
        )

        manifests = generate_sts_manifest(df, tmp_path, "test_db")

        assert len(manifests) == 1
        assert "container" in manifests

    def test_creates_output_directory(self, tmp_path: Path):
        """Test output directory is created if it doesn't exist."""
        output_dir = tmp_path / "nested" / "manifests"
        df = pd.DataFrame(
            {"url": ["https://account.blob.core.windows.net/container/file.pdf"]}
        )

        manifests = generate_sts_manifest(df, output_dir, "test_db")

        assert output_dir.exists()
        assert len(manifests) == 1


class TestGenerateGcloudCommands:
    """Tests for generate_gcloud_commands function."""

    def test_generates_commands_for_each_container(self, tmp_path: Path):
        """Test generating gcloud commands for each container."""
        manifest1 = tmp_path / "test_container1_manifest.csv"
        manifest2 = tmp_path / "test_container2_manifest.csv"
        manifest1.write_text("file1.pdf\n")
        manifest2.write_text("file2.pdf\n")

        manifests = {"container1": manifest1, "container2": manifest2}

        commands = list(generate_gcloud_commands(manifests, "my-bucket"))

        assert len(commands) == 2
        assert "container1" in commands[0]
        assert "container2" in commands[1]
        assert "my-bucket" in commands[0]
        assert "gcloud transfer jobs create" in commands[0]

    def test_includes_manifest_upload_command(self, tmp_path: Path):
        """Test includes gcloud storage cp command for manifest upload."""
        manifest = tmp_path / "test_container_manifest.csv"
        manifest.write_text("file.pdf\n")

        manifests = {"container": manifest}

        commands = list(generate_gcloud_commands(manifests, "my-bucket"))

        assert len(commands) == 1
        assert "gcloud storage cp" in commands[0]

    def test_empty_manifests_yields_nothing(self):
        """Test empty manifests dict yields no commands."""
        commands = list(generate_gcloud_commands({}, "my-bucket"))

        assert len(commands) == 0


class TestUploadFromParquet:
    """Tests for upload_from_parquet function."""

    def test_uploads_files_with_local_path(self, tmp_path: Path):
        """Test uploading files listed in parquet."""
        # Create local files
        resources = tmp_path / "resources"
        resources.mkdir()
        (resources / "file1.pdf").write_text("content1")
        (resources / "file2.pdf").write_text("content2")

        df = pd.DataFrame(
            {
                "local_path": ["resources/file1.pdf", "resources/file2.pdf"],
            }
        )

        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []

        result = upload_from_parquet(df, tmp_path, mock_bucket, show_progress=False)

        assert len(result["uploaded"]) == 2
        assert len(result["skipped"]) == 0
        assert len(result["failed"]) == 0

    def test_reports_missing_files_as_failed(self, tmp_path: Path):
        """Test missing files are reported as failed."""
        df = pd.DataFrame(
            {
                "local_path": ["resources/missing.pdf"],
            }
        )

        mock_bucket = MagicMock()

        result = upload_from_parquet(df, tmp_path, mock_bucket, show_progress=False)

        assert len(result["uploaded"]) == 0
        assert len(result["failed"]) == 1
        assert "File not found" in result["failed"][0][1]

    def test_skips_existing_blobs_when_not_overwriting(self, tmp_path: Path):
        """Test existing blobs are skipped when overwrite=False."""
        resources = tmp_path / "resources"
        resources.mkdir()
        (resources / "file.pdf").write_text("content")

        df = pd.DataFrame({"local_path": ["resources/file.pdf"]})

        mock_bucket = MagicMock()
        existing_blob = MagicMock()
        existing_blob.name = "resources/file.pdf"
        mock_bucket.list_blobs.return_value = [existing_blob]

        result = upload_from_parquet(
            df, tmp_path, mock_bucket, overwrite=False, show_progress=False
        )

        assert len(result["uploaded"]) == 0
        assert len(result["skipped"]) == 1

    def test_applies_prefix_to_blob_names(self, tmp_path: Path):
        """Test prefix is applied to destination blob names."""
        resources = tmp_path / "resources"
        resources.mkdir()
        (resources / "file.pdf").write_text("content")

        df = pd.DataFrame({"local_path": ["resources/file.pdf"]})

        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []

        upload_from_parquet(
            df, tmp_path, mock_bucket, prefix="my/prefix", show_progress=False
        )

        mock_bucket.blob.assert_called_with("my/prefix/resources/file.pdf")

    def test_handles_upload_exceptions(self, tmp_path: Path):
        """Test upload exceptions are caught and reported."""
        resources = tmp_path / "resources"
        resources.mkdir()
        (resources / "file.pdf").write_text("content")

        df = pd.DataFrame({"local_path": ["resources/file.pdf"]})

        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.upload_from_filename.side_effect = Exception("Network error")
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []

        result = upload_from_parquet(df, tmp_path, mock_bucket, show_progress=False)

        assert len(result["uploaded"]) == 0
        assert len(result["failed"]) == 1
        assert "Network error" in result["failed"][0][1]

    def test_empty_dataframe_returns_empty_results(self, tmp_path: Path):
        """Test empty DataFrame returns empty results."""
        df = pd.DataFrame({"local_path": []})

        mock_bucket = MagicMock()

        result = upload_from_parquet(df, tmp_path, mock_bucket, show_progress=False)

        assert result["uploaded"] == ()
        assert result["skipped"] == ()
        assert result["failed"] == ()

    def test_returns_tuples(self, tmp_path: Path):
        """Test result values are tuples."""
        resources = tmp_path / "resources"
        resources.mkdir()
        (resources / "file.pdf").write_text("content")

        df = pd.DataFrame({"local_path": ["resources/file.pdf"]})

        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []

        result = upload_from_parquet(df, tmp_path, mock_bucket, show_progress=False)

        assert isinstance(result["uploaded"], tuple)
        assert isinstance(result["skipped"], tuple)
        assert isinstance(result["failed"], tuple)
