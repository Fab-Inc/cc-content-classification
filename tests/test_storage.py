"""Unit tests for storage module."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from cc_content_classification.storage import (
    _upload_worker,
    blob_exists,
    get_bucket,
    get_gcs_client,
    iter_local_files,
    list_existing_blobs,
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

    def test_nonexistent_path_raises(self, tmp_path: Path):
        """Test that a nonexistent path raises FileNotFoundError."""
        nonexistent = tmp_path / "does_not_exist"

        with pytest.raises(FileNotFoundError, match="Path does not exist"):
            list(iter_local_files(nonexistent))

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


class TestListExistingBlobs:
    """Tests for list_existing_blobs function."""

    def test_returns_set_of_blob_names(self):
        """Test returns a set of blob names."""
        mock_bucket = MagicMock()
        mock_blob1 = MagicMock()
        mock_blob1.name = "file1.txt"
        mock_blob2 = MagicMock()
        mock_blob2.name = "file2.txt"
        mock_bucket.list_blobs.return_value = [mock_blob1, mock_blob2]

        result = list_existing_blobs(mock_bucket)

        assert result == {"file1.txt", "file2.txt"}
        mock_bucket.list_blobs.assert_called_once_with(prefix=None)

    def test_filters_by_prefix(self):
        """Test filters blobs by prefix."""
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.name = "my/prefix/file.txt"
        mock_bucket.list_blobs.return_value = [mock_blob]

        result = list_existing_blobs(mock_bucket, prefix="my/prefix")

        assert result == {"my/prefix/file.txt"}
        mock_bucket.list_blobs.assert_called_once_with(prefix="my/prefix")

    def test_returns_empty_set_when_no_blobs(self):
        """Test returns empty set when no blobs match."""
        mock_bucket = MagicMock()
        mock_bucket.list_blobs.return_value = []

        result = list_existing_blobs(mock_bucket)

        assert result == set()


class TestUploadWorker:
    """Tests for _upload_worker function."""

    def test_successful_upload(self, tmp_path: Path):
        """Test worker returns None error on successful upload."""
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_bucket.blob.return_value = mock_blob

        local_file = tmp_path / "test.txt"
        local_file.write_text("content")

        task = {
            "local_file": local_file,
            "blob_name": "dest/test.txt",
            "relative_path": "test.txt",
        }

        relative_path, error = _upload_worker(mock_bucket, task)

        assert relative_path == "test.txt"
        assert error is None
        mock_bucket.blob.assert_called_once_with("dest/test.txt")
        mock_blob.upload_from_filename.assert_called_once_with(str(local_file))

    def test_failed_upload(self, tmp_path: Path):
        """Test worker returns error message on failure."""
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.upload_from_filename.side_effect = Exception("Network error")
        mock_bucket.blob.return_value = mock_blob

        local_file = tmp_path / "test.txt"
        local_file.write_text("content")

        task = {
            "local_file": local_file,
            "blob_name": "dest/test.txt",
            "relative_path": "test.txt",
        }

        relative_path, error = _upload_worker(mock_bucket, task)

        assert relative_path == "test.txt"
        assert error == "Network error"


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
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []  # No existing blobs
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
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []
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
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []
        mock_client.bucket.return_value = mock_bucket

        upload_directory_to_gcs(
            tmp_path, "my-bucket", prefix="my/prefix/", client=mock_client
        )

        mock_bucket.blob.assert_called_with("my/prefix/file.txt")

    def test_tracks_skipped_files_via_batch_check(self, tmp_path: Path):
        """Test skipped files are tracked via batch existence check."""
        (tmp_path / "file.txt").write_text("content")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.name = "file.txt"
        mock_bucket.blob.return_value = mock_blob
        # Simulate that file already exists in bucket
        mock_bucket.list_blobs.return_value = [mock_blob]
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
        mock_blob.upload_from_filename.side_effect = Exception("Upload failed")
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []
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
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []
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
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []
        mock_client.bucket.return_value = mock_bucket
        mock_get_client.return_value = mock_client

        upload_directory_to_gcs(tmp_path, "my-bucket", project="my-project")

        mock_get_client.assert_called_once_with(project="my-project")

    def test_concurrent_uploads_with_max_workers(self, tmp_path: Path):
        """Test concurrent uploads work with max_workers > 1."""
        for i in range(5):
            (tmp_path / f"file{i}.txt").write_text(f"content{i}")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []
        mock_client.bucket.return_value = mock_bucket

        result = upload_directory_to_gcs(
            tmp_path, "my-bucket", client=mock_client, max_workers=4
        )

        assert len(result["uploaded"]) == 5
        assert len(result["skipped"]) == 0
        assert len(result["failed"]) == 0

    def test_skips_existing_blobs_with_prefix(self, tmp_path: Path):
        """Test that existing blobs with prefix are correctly skipped."""
        (tmp_path / "file1.txt").write_text("content1")
        (tmp_path / "file2.txt").write_text("content2")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_bucket.blob.return_value = mock_blob
        # Only file1 exists in bucket
        existing_blob = MagicMock()
        existing_blob.name = "my/prefix/file1.txt"
        mock_bucket.list_blobs.return_value = [existing_blob]
        mock_client.bucket.return_value = mock_bucket

        result = upload_directory_to_gcs(
            tmp_path,
            "my-bucket",
            prefix="my/prefix",
            overwrite=False,
            client=mock_client,
        )

        assert len(result["uploaded"]) == 1
        assert len(result["skipped"]) == 1
        assert "file1.txt" in result["skipped"]
        assert "file2.txt" in result["uploaded"]

    def test_overwrite_skips_batch_check(self, tmp_path: Path):
        """Test that overwrite=True uploads all files without checking existence."""
        (tmp_path / "file.txt").write_text("content")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_bucket.blob.return_value = mock_blob
        mock_client.bucket.return_value = mock_bucket

        result = upload_directory_to_gcs(
            tmp_path, "my-bucket", overwrite=True, client=mock_client
        )

        # list_blobs should not be called when overwrite=True
        mock_bucket.list_blobs.assert_not_called()
        assert len(result["uploaded"]) == 1

    def test_empty_directory_returns_empty_results(self, tmp_path: Path):
        """Test empty directory returns empty results."""
        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_client.bucket.return_value = mock_bucket

        result = upload_directory_to_gcs(tmp_path, "my-bucket", client=mock_client)

        assert result["uploaded"] == ()
        assert result["skipped"] == ()
        assert result["failed"] == ()

    def test_filters_by_include_extensions(self, tmp_path: Path):
        """Test only files with specified extensions are uploaded."""
        (tmp_path / "file.pdf").write_text("pdf")
        (tmp_path / "file.docx").write_text("docx")
        (tmp_path / "file.png").write_text("png")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []
        mock_client.bucket.return_value = mock_bucket

        result = upload_directory_to_gcs(
            tmp_path,
            "my-bucket",
            include_extensions=("pdf", "docx"),
            client=mock_client,
        )

        assert len(result["uploaded"]) == 2
        assert len(result["skipped"]) == 1  # png skipped
        assert "file.png" in result["skipped"]

    def test_include_extensions_case_insensitive(self, tmp_path: Path):
        """Test include_extensions matching is case-insensitive."""
        (tmp_path / "file.PDF").write_text("pdf")
        (tmp_path / "file.Docx").write_text("docx")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []
        mock_client.bucket.return_value = mock_bucket

        result = upload_directory_to_gcs(
            tmp_path,
            "my-bucket",
            include_extensions=("pdf", "docx"),
            client=mock_client,
        )

        assert len(result["uploaded"]) == 2
        assert len(result["skipped"]) == 0

    def test_skip_and_include_extensions_combined(self, tmp_path: Path):
        """Test skip_extensions and include_extensions work together."""
        (tmp_path / "file.pdf").write_text("pdf")
        (tmp_path / "file.zip").write_text("zip")
        (tmp_path / "file.png").write_text("png")

        mock_client = MagicMock()
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_bucket.blob.return_value = mock_blob
        mock_bucket.list_blobs.return_value = []
        mock_client.bucket.return_value = mock_bucket

        result = upload_directory_to_gcs(
            tmp_path,
            "my-bucket",
            skip_extensions=(".zip",),
            include_extensions=("pdf", "png"),
            client=mock_client,
        )

        # zip is skipped by skip_extensions
        # png is allowed by include_extensions
        # pdf is allowed by include_extensions
        assert len(result["uploaded"]) == 2
        assert len(result["skipped"]) == 1
        assert "file.zip" in result["skipped"]
