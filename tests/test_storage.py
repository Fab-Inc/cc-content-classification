"""Unit tests for storage module."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from cc_content_classification.storage import (
    blob_exists,
    get_bucket,
    get_gcs_client,
    iter_local_files,
    upload_directory_to_gcs,
    upload_file_to_gcs,
)


class TestIterLocalFiles:
    """Tests for iter_local_files function."""

    def test_single_file(self, tmp_path: Path):
        """Test iterating a single file returns that file."""
        file = tmp_path / "test.txt"
        file.write_text("content")

        result = list(iter_local_files(file))

        assert result == [file]

    def test_directory_with_files(self, tmp_path: Path):
        """Test iterating a directory returns all files."""
        (tmp_path / "file1.txt").write_text("content1")
        (tmp_path / "file2.txt").write_text("content2")

        result = list(iter_local_files(tmp_path))

        assert len(result) == 2
        assert tmp_path / "file1.txt" in result
        assert tmp_path / "file2.txt" in result

    def test_nested_directories(self, tmp_path: Path):
        """Test iterating nested directories returns all files recursively."""
        (tmp_path / "file1.txt").write_text("content1")
        subdir = tmp_path / "subdir"
        subdir.mkdir()
        (subdir / "file2.txt").write_text("content2")
        subsubdir = subdir / "subsubdir"
        subsubdir.mkdir()
        (subsubdir / "file3.txt").write_text("content3")

        result = list(iter_local_files(tmp_path))

        assert len(result) == 3

    def test_empty_directory(self, tmp_path: Path):
        """Test iterating an empty directory returns no files."""
        result = list(iter_local_files(tmp_path))

        assert result == []

    def test_skips_directories(self, tmp_path: Path):
        """Test that directories themselves are not yielded."""
        subdir = tmp_path / "subdir"
        subdir.mkdir()
        (subdir / "file.txt").write_text("content")

        result = list(iter_local_files(tmp_path))

        assert len(result) == 1
        assert all(f.is_file() for f in result)


class TestGetGcsClient:
    """Tests for get_gcs_client function."""

    @patch("cc_content_classification.storage.storage.Client")
    def test_creates_client_without_project(self, mock_client_class):
        """Test client creation without project ID."""
        get_gcs_client()

        mock_client_class.assert_called_once_with(project=None)

    @patch("cc_content_classification.storage.storage.Client")
    def test_creates_client_with_project(self, mock_client_class):
        """Test client creation with project ID."""
        get_gcs_client(project="my-project")

        mock_client_class.assert_called_once_with(project="my-project")


class TestGetBucket:
    """Tests for get_bucket function."""

    def test_returns_bucket(self):
        """Test that get_bucket calls client.bucket()."""
        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_client.bucket.return_value = mock_bucket

        result = get_bucket(mock_client, "my-bucket")

        mock_client.bucket.assert_called_once_with("my-bucket")
        assert result == mock_bucket


class TestBlobExists:
    """Tests for blob_exists function."""

    def test_returns_true_when_exists(self):
        """Test returns True when blob exists."""
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.exists.return_value = True
        mock_bucket.blob.return_value = mock_blob

        result = blob_exists(mock_bucket, "path/to/file.txt")

        mock_bucket.blob.assert_called_once_with("path/to/file.txt")
        assert result is True

    def test_returns_false_when_not_exists(self):
        """Test returns False when blob does not exist."""
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.exists.return_value = False
        mock_bucket.blob.return_value = mock_blob

        result = blob_exists(mock_bucket, "path/to/file.txt")

        assert result is False


class TestUploadFileToGcs:
    """Tests for upload_file_to_gcs function."""

    def test_uploads_file(self, tmp_path: Path):
        """Test file is uploaded when it doesn't exist."""
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.exists.return_value = False
        mock_bucket.blob.return_value = mock_blob

        local_file = tmp_path / "test.txt"
        local_file.write_text("content")

        result = upload_file_to_gcs(mock_bucket, local_file, "dest/test.txt")

        assert result is True
        mock_blob.upload_from_filename.assert_called_once_with(str(local_file))

    def test_skips_existing_file_without_overwrite(self, tmp_path: Path):
        """Test file is skipped when it exists and overwrite is False."""
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.exists.return_value = True
        mock_bucket.blob.return_value = mock_blob

        local_file = tmp_path / "test.txt"
        local_file.write_text("content")

        result = upload_file_to_gcs(
            mock_bucket, local_file, "dest/test.txt", overwrite=False
        )

        assert result is False
        mock_blob.upload_from_filename.assert_not_called()

    def test_overwrites_existing_file_with_overwrite(self, tmp_path: Path):
        """Test file is uploaded when it exists and overwrite is True."""
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.exists.return_value = True
        mock_bucket.blob.return_value = mock_blob

        local_file = tmp_path / "test.txt"
        local_file.write_text("content")

        result = upload_file_to_gcs(
            mock_bucket, local_file, "dest/test.txt", overwrite=True
        )

        assert result is True
        mock_blob.upload_from_filename.assert_called_once()


class TestUploadDirectoryToGcs:
    """Tests for upload_directory_to_gcs function."""

    def test_uploads_all_files(self, tmp_path: Path):
        """Test all files in directory are uploaded."""
        (tmp_path / "file1.txt").write_text("content1")
        (tmp_path / "file2.txt").write_text("content2")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.exists.return_value = False
        mock_bucket.blob.return_value = mock_blob
        mock_client.bucket.return_value = mock_bucket

        result = upload_directory_to_gcs(tmp_path, "my-bucket", client=mock_client)

        assert len(result["uploaded"]) == 2
        assert len(result["skipped"]) == 0
        assert len(result["failed"]) == 0

    def test_applies_prefix(self, tmp_path: Path):
        """Test prefix is applied to blob names."""
        (tmp_path / "file.txt").write_text("content")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.exists.return_value = False
        mock_bucket.blob.return_value = mock_blob
        mock_client.bucket.return_value = mock_bucket

        upload_directory_to_gcs(
            tmp_path, "my-bucket", prefix="my/prefix", client=mock_client
        )

        mock_bucket.blob.assert_called_with("my/prefix/file.txt")

    def test_strips_trailing_slash_from_prefix(self, tmp_path: Path):
        """Test trailing slash is stripped from prefix."""
        (tmp_path / "file.txt").write_text("content")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.exists.return_value = False
        mock_bucket.blob.return_value = mock_blob
        mock_client.bucket.return_value = mock_bucket

        upload_directory_to_gcs(
            tmp_path, "my-bucket", prefix="my/prefix/", client=mock_client
        )

        mock_bucket.blob.assert_called_with("my/prefix/file.txt")

    def test_tracks_skipped_files(self, tmp_path: Path):
        """Test skipped files are tracked."""
        (tmp_path / "file.txt").write_text("content")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.exists.return_value = True
        mock_bucket.blob.return_value = mock_blob
        mock_client.bucket.return_value = mock_bucket

        result = upload_directory_to_gcs(
            tmp_path, "my-bucket", overwrite=False, client=mock_client
        )

        assert len(result["uploaded"]) == 0
        assert len(result["skipped"]) == 1
        assert "file.txt" in result["skipped"]

    def test_tracks_failed_files(self, tmp_path: Path):
        """Test failed uploads are tracked with error messages."""
        (tmp_path / "file.txt").write_text("content")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.exists.return_value = False
        mock_blob.upload_from_filename.side_effect = Exception("Upload failed")
        mock_bucket.blob.return_value = mock_blob
        mock_client.bucket.return_value = mock_bucket

        result = upload_directory_to_gcs(tmp_path, "my-bucket", client=mock_client)

        assert len(result["uploaded"]) == 0
        assert len(result["failed"]) == 1
        assert result["failed"][0][0] == "file.txt"
        assert "Upload failed" in result["failed"][0][1]

    def test_returns_tuples(self, tmp_path: Path):
        """Test result values are tuples."""
        (tmp_path / "file.txt").write_text("content")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.exists.return_value = False
        mock_bucket.blob.return_value = mock_blob
        mock_client.bucket.return_value = mock_bucket

        result = upload_directory_to_gcs(tmp_path, "my-bucket", client=mock_client)

        assert isinstance(result["uploaded"], tuple)
        assert isinstance(result["skipped"], tuple)
        assert isinstance(result["failed"], tuple)

    @patch("cc_content_classification.storage.get_gcs_client")
    def test_creates_client_with_project(self, mock_get_client, tmp_path: Path):
        """Test client is created with project when not provided."""
        (tmp_path / "file.txt").write_text("content")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.exists.return_value = False
        mock_bucket.blob.return_value = mock_blob
        mock_client.bucket.return_value = mock_bucket
        mock_get_client.return_value = mock_client

        upload_directory_to_gcs(tmp_path, "my-bucket", project="my-project")

        mock_get_client.assert_called_once_with(project="my-project")
