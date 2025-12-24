"""Test cases for the SFTP processing module."""

import stat
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
from typer.testing import CliRunner

from cc_content_classification.cmd import app
from cc_content_classification.sftp_processing import (
    SFTPConfigurationError,
    SFTPFile,
    build_classification_text,
    classify_sftp_file,
    generate_file_id,
    get_sftp_config_from_env,
    list_files_recursive,
    process_sftp_folder,
)


@pytest.fixture
def runner() -> CliRunner:
    """Fixture for invoking command-line interfaces."""
    return CliRunner()


class TestGetSFTPConfigFromEnv:
    """Tests for get_sftp_config_from_env function."""

    def test_loads_password_auth(self, monkeypatch):
        """Test loading config with password authentication."""
        monkeypatch.setenv("SFTP_HOST", "sftp.example.com")
        monkeypatch.setenv("SFTP_USER", "testuser")
        monkeypatch.setenv("SFTP_PASSWORD", "testpass")

        config = get_sftp_config_from_env()

        assert config["host"] == "sftp.example.com"
        assert config["username"] == "testuser"
        assert config["password"] == "testpass"
        assert config["port"] == 22
        assert config["key_path"] is None

    def test_loads_key_auth(self, monkeypatch):
        """Test loading config with key authentication."""
        monkeypatch.setenv("SFTP_HOST", "sftp.example.com")
        monkeypatch.setenv("SFTP_USER", "testuser")
        monkeypatch.setenv("SFTP_KEY_PATH", "/path/to/key")
        monkeypatch.setenv("SFTP_KEY_PASSPHRASE", "keypass")
        monkeypatch.delenv("SFTP_PASSWORD", raising=False)

        config = get_sftp_config_from_env()

        assert config["host"] == "sftp.example.com"
        assert config["username"] == "testuser"
        assert config["key_path"] == "/path/to/key"
        assert config["key_passphrase"] == "keypass"
        assert config["password"] is None

    def test_custom_port(self, monkeypatch):
        """Test loading config with custom port."""
        monkeypatch.setenv("SFTP_HOST", "sftp.example.com")
        monkeypatch.setenv("SFTP_USER", "testuser")
        monkeypatch.setenv("SFTP_PASSWORD", "testpass")
        monkeypatch.setenv("SFTP_PORT", "2222")

        config = get_sftp_config_from_env()

        assert config["port"] == 2222

    def test_raises_on_missing_host(self, monkeypatch):
        """Test error when SFTP_HOST is missing."""
        monkeypatch.delenv("SFTP_HOST", raising=False)

        with pytest.raises(SFTPConfigurationError) as exc_info:
            get_sftp_config_from_env()

        assert "SFTP_HOST" in str(exc_info.value)

    def test_raises_on_missing_user(self, monkeypatch):
        """Test error when SFTP_USER is missing."""
        monkeypatch.setenv("SFTP_HOST", "sftp.example.com")
        monkeypatch.delenv("SFTP_USER", raising=False)

        with pytest.raises(SFTPConfigurationError) as exc_info:
            get_sftp_config_from_env()

        assert "SFTP_USER" in str(exc_info.value)

    def test_raises_on_missing_auth(self, monkeypatch):
        """Test error when neither password nor key is provided."""
        monkeypatch.setenv("SFTP_HOST", "sftp.example.com")
        monkeypatch.setenv("SFTP_USER", "testuser")
        monkeypatch.delenv("SFTP_PASSWORD", raising=False)
        monkeypatch.delenv("SFTP_KEY_PATH", raising=False)

        with pytest.raises(SFTPConfigurationError) as exc_info:
            get_sftp_config_from_env()

        assert "SFTP_PASSWORD or SFTP_KEY_PATH" in str(exc_info.value)

    def test_raises_on_invalid_port(self, monkeypatch):
        """Test error when port is not an integer."""
        monkeypatch.setenv("SFTP_HOST", "sftp.example.com")
        monkeypatch.setenv("SFTP_USER", "testuser")
        monkeypatch.setenv("SFTP_PASSWORD", "testpass")
        monkeypatch.setenv("SFTP_PORT", "invalid")

        with pytest.raises(SFTPConfigurationError) as exc_info:
            get_sftp_config_from_env()

        assert "integer" in str(exc_info.value)


class TestGenerateFileId:
    """Tests for generate_file_id function."""

    def test_consistent_hash(self):
        """Test that the same path always produces the same hash."""
        path = "folder/subfolder/file.pdf"

        id1 = generate_file_id(path)
        id2 = generate_file_id(path)

        assert id1 == id2
        assert len(id1) == 32  # MD5 produces 32 hex characters

    def test_different_paths_different_ids(self):
        """Test that different paths produce different hashes."""
        path1 = "folder/file1.pdf"
        path2 = "folder/file2.pdf"

        id1 = generate_file_id(path1)
        id2 = generate_file_id(path2)

        assert id1 != id2

    def test_hash_format(self):
        """Test that the hash is a valid hexadecimal string."""
        path = "test/path/file.pdf"

        file_id = generate_file_id(path)

        assert all(c in "0123456789abcdef" for c in file_id)


class TestBuildClassificationText:
    """Tests for build_classification_text function."""

    def test_combines_folders_and_filename(self):
        """Test that folder names and filename are combined correctly."""
        sftp_file = SFTPFile(
            relative_path="math/grade1/lesson_plan.pdf",
            file_name="lesson_plan.pdf",
            parent_folders=["math", "grade1"],
            file_ext="pdf",
            file_id="abc123",
        )

        result = build_classification_text(sftp_file)

        assert result == "math grade1 lesson_plan.pdf"

    def test_handles_no_parent_folders(self):
        """Test handling of files in root directory."""
        sftp_file = SFTPFile(
            relative_path="file.pdf",
            file_name="file.pdf",
            parent_folders=[],
            file_ext="pdf",
            file_id="abc123",
        )

        result = build_classification_text(sftp_file)

        assert result == "file.pdf"

    def test_lowercase_output(self):
        """Test that output is lowercased."""
        sftp_file = SFTPFile(
            relative_path="MATH/Grade1/LESSON_PLAN.PDF",
            file_name="LESSON_PLAN.PDF",
            parent_folders=["MATH", "Grade1"],
            file_ext="pdf",
            file_id="abc123",
        )

        result = build_classification_text(sftp_file)

        assert result == "math grade1 lesson_plan.pdf"


class TestClassifySFTPFile:
    """Tests for classify_sftp_file function."""

    def test_matches_lesson_plan(self):
        """Test matching a file as lesson plan."""
        sftp_file = SFTPFile(
            relative_path="education/lesson plan math.pdf",
            file_name="lesson plan math.pdf",
            parent_folders=["education"],
            file_ext="pdf",
            file_id="abc123",
        )
        categories = ["lesson plan", "storybook", "textbook"]

        category, score, matched_text, duplicates = classify_sftp_file(
            sftp_file, categories, threshold=90
        )

        assert category == "lesson plan"
        assert score > 90
        assert matched_text is not None
        assert duplicates == []

    def test_matches_storybook(self):
        """Test matching a file as storybook."""
        sftp_file = SFTPFile(
            relative_path="storybook/adventure.pdf",
            file_name="adventure.pdf",
            parent_folders=["storybook"],
            file_ext="pdf",
            file_id="abc123",
        )
        categories = ["lesson plan", "storybook", "textbook"]

        category, score, matched_text, duplicates = classify_sftp_file(
            sftp_file, categories, threshold=90
        )

        assert category == "storybook"
        assert score > 90

    def test_matches_textbook(self):
        """Test matching a file as textbook."""
        sftp_file = SFTPFile(
            relative_path="textbook/math grade5.pdf",
            file_name="math grade5.pdf",
            parent_folders=["textbook"],
            file_ext="pdf",
            file_id="abc123",
        )
        categories = ["lesson plan", "storybook", "textbook"]

        category, score, matched_text, duplicates = classify_sftp_file(
            sftp_file, categories, threshold=90
        )

        assert category == "textbook"
        assert score > 90

    def test_handles_duplicates(self):
        """Test handling when file matches multiple categories."""
        # A file that matches both lesson plan and textbook
        sftp_file = SFTPFile(
            relative_path="lesson plan textbook guide.pdf",
            file_name="lesson plan textbook guide.pdf",
            parent_folders=[],
            file_ext="pdf",
            file_id="abc123",
        )
        categories = ["lesson plan", "textbook"]

        category, score, matched_text, duplicates = classify_sftp_file(
            sftp_file, categories, threshold=90
        )

        # First category should be primary, second should be duplicate
        assert category == "lesson plan"
        assert duplicates == ["textbook"]

    def test_respects_threshold(self):
        """Test that threshold is respected."""
        sftp_file = SFTPFile(
            relative_path="random_file.pdf",
            file_name="random_file.pdf",
            parent_folders=[],
            file_ext="pdf",
            file_id="abc123",
        )
        categories = ["lesson plan", "storybook", "textbook"]

        # With very high threshold, should not match
        category, score, matched_text, duplicates = classify_sftp_file(
            sftp_file, categories, threshold=99
        )

        assert category is None
        assert score == 0
        assert matched_text is None

    def test_returns_none_below_threshold(self):
        """Test that None is returned when no match above threshold."""
        sftp_file = SFTPFile(
            relative_path="unrelated/document.pdf",
            file_name="document.pdf",
            parent_folders=["unrelated"],
            file_ext="pdf",
            file_id="abc123",
        )
        categories = ["lesson plan", "storybook", "textbook"]

        category, score, matched_text, duplicates = classify_sftp_file(
            sftp_file, categories, threshold=95
        )

        assert category is None
        assert matched_text is None
        assert duplicates == []


class TestListFilesRecursive:
    """Tests for list_files_recursive function."""

    def test_lists_files_in_directory(self):
        """Test listing files in a simple directory."""
        mock_sftp = MagicMock()

        # Create mock file entry
        file_entry = MagicMock()
        file_entry.filename = "test.pdf"
        file_entry.st_mode = stat.S_IFREG  # Regular file

        mock_sftp.listdir_attr.return_value = [file_entry]

        files = list(list_files_recursive(mock_sftp, "/root"))

        assert len(files) == 1
        assert files[0].file_name == "test.pdf"
        assert files[0].file_ext == "pdf"
        assert files[0].parent_folders == []

    def test_handles_nested_directories(self):
        """Test listing files in nested directories."""
        mock_sftp = MagicMock()

        # Create mock directory entry
        dir_entry = MagicMock()
        dir_entry.filename = "subdir"
        dir_entry.st_mode = stat.S_IFDIR  # Directory

        # Create mock file entry
        file_entry = MagicMock()
        file_entry.filename = "nested.pdf"
        file_entry.st_mode = stat.S_IFREG  # Regular file

        # First call returns directory, second call returns file
        mock_sftp.listdir_attr.side_effect = [[dir_entry], [file_entry]]

        files = list(list_files_recursive(mock_sftp, "/root"))

        assert len(files) == 1
        assert files[0].file_name == "nested.pdf"
        assert files[0].parent_folders == ["subdir"]
        assert files[0].relative_path == "subdir/nested.pdf"

    def test_handles_permission_denied(self):
        """Test graceful handling of permission denied errors."""
        mock_sftp = MagicMock()

        # Simulate permission denied
        mock_sftp.listdir_attr.side_effect = OSError("Permission denied")

        files = list(list_files_recursive(mock_sftp, "/root"))

        assert len(files) == 0  # Should return empty, not raise


class TestProcessSFTPFolder:
    """Tests for process_sftp_folder function."""

    def test_returns_metadata_and_urls(self):
        """Test that function returns both metadata and URL records."""
        mock_sftp = MagicMock()

        file_entry = MagicMock()
        file_entry.filename = "lesson_plan.pdf"
        file_entry.st_mode = stat.S_IFREG

        mock_sftp.listdir_attr.return_value = [file_entry]

        metadata, urls = process_sftp_folder(
            mock_sftp,
            "/website",
            "sftp.example.com",
            ["lesson plan"],
            threshold=70,
        )

        assert len(metadata) == 1
        assert len(urls) == 1

        # Check metadata structure
        assert metadata[0]["_id"] is not None
        assert metadata[0]["website"] == "website"
        assert metadata[0]["file_name"] == "lesson_plan.pdf"

        # Check URL structure
        assert urls[0]["_id"] is not None
        assert "sftp://" in urls[0]["url"]
        assert urls[0]["file_ext"] == "pdf"

    def test_skip_existing_skips_when_file_exists(self, tmp_path: Path):
        """Test that skip_existing=True skips download when file exists locally."""
        mock_sftp = MagicMock()

        file_entry = MagicMock()
        file_entry.filename = "lesson_plan.pdf"
        file_entry.st_mode = stat.S_IFREG

        mock_sftp.listdir_attr.return_value = [file_entry]

        # Create the local file that should be skipped
        resource_dir = tmp_path / "resources" / "website"
        resource_dir.mkdir(parents=True)
        existing_file = resource_dir / "lesson_plan.pdf"
        existing_file.write_text("existing content")

        progress_messages = []

        def capture_progress(msg: str) -> None:
            progress_messages.append(msg)

        metadata, urls = process_sftp_folder(
            mock_sftp,
            "/website",
            "sftp.example.com",
            ["lesson plan"],
            threshold=70,
            download=True,
            output_dir=tmp_path,
            download_classified_only=False,
            skip_existing=True,
            progress_callback=capture_progress,
        )

        # Should NOT have called sftp.get (the download function)
        mock_sftp.get.assert_not_called()

        # Should have reported skip message
        assert any("Skipped (exists)" in msg for msg in progress_messages)

        # local_path should still be populated
        assert urls[0]["local_path"] is not None
        assert "lesson_plan.pdf" in urls[0]["local_path"]

    def test_skip_existing_downloads_when_file_missing(self, tmp_path: Path):
        """Test that skip_existing=True still downloads when file doesn't exist."""
        mock_sftp = MagicMock()

        file_entry = MagicMock()
        file_entry.filename = "lesson_plan.pdf"
        file_entry.st_mode = stat.S_IFREG

        mock_sftp.listdir_attr.return_value = [file_entry]

        progress_messages = []

        def capture_progress(msg: str) -> None:
            progress_messages.append(msg)

        metadata, urls = process_sftp_folder(
            mock_sftp,
            "/website",
            "sftp.example.com",
            ["lesson plan"],
            threshold=70,
            download=True,
            output_dir=tmp_path,
            download_classified_only=False,
            skip_existing=True,
            progress_callback=capture_progress,
        )

        # Should have called sftp.get (the download function)
        mock_sftp.get.assert_called_once()

        # Should have reported download message
        assert any("Downloaded" in msg for msg in progress_messages)

    def test_skip_existing_false_downloads_even_when_exists(self, tmp_path: Path):
        """Test that skip_existing=False downloads even when file exists."""
        mock_sftp = MagicMock()

        file_entry = MagicMock()
        file_entry.filename = "lesson_plan.pdf"
        file_entry.st_mode = stat.S_IFREG

        mock_sftp.listdir_attr.return_value = [file_entry]

        # Create the local file
        resource_dir = tmp_path / "resources" / "website"
        resource_dir.mkdir(parents=True)
        existing_file = resource_dir / "lesson_plan.pdf"
        existing_file.write_text("existing content")

        metadata, urls = process_sftp_folder(
            mock_sftp,
            "/website",
            "sftp.example.com",
            ["lesson plan"],
            threshold=70,
            download=True,
            output_dir=tmp_path,
            download_classified_only=False,
            skip_existing=False,
        )

        # Should have called sftp.get even though file exists
        mock_sftp.get.assert_called_once()

    def test_pdf_only_downloads_only_pdfs(self, tmp_path: Path):
        """Test that pdf_only=True only downloads PDF files."""
        mock_sftp = MagicMock()

        pdf_entry = MagicMock()
        pdf_entry.filename = "document.pdf"
        pdf_entry.st_mode = stat.S_IFREG

        docx_entry = MagicMock()
        docx_entry.filename = "document.docx"
        docx_entry.st_mode = stat.S_IFREG

        mock_sftp.listdir_attr.return_value = [pdf_entry, docx_entry]

        progress_messages = []

        def capture_progress(msg: str) -> None:
            progress_messages.append(msg)

        metadata, urls = process_sftp_folder(
            mock_sftp,
            "/website",
            "sftp.example.com",
            ["lesson plan"],
            threshold=70,
            download=True,
            output_dir=tmp_path,
            download_classified_only=False,
            pdf_only=True,
            progress_callback=capture_progress,
        )

        # Should only download the PDF file (one call)
        assert mock_sftp.get.call_count == 1

        # Check that only PDF was downloaded
        downloaded_files = [msg for msg in progress_messages if "Downloaded" in msg]
        assert len(downloaded_files) == 1
        assert "document.pdf" in downloaded_files[0]

    def test_pdf_only_false_downloads_all_files(self, tmp_path: Path):
        """Test that pdf_only=False downloads all file types."""
        mock_sftp = MagicMock()

        pdf_entry = MagicMock()
        pdf_entry.filename = "document.pdf"
        pdf_entry.st_mode = stat.S_IFREG

        docx_entry = MagicMock()
        docx_entry.filename = "document.docx"
        docx_entry.st_mode = stat.S_IFREG

        mock_sftp.listdir_attr.return_value = [pdf_entry, docx_entry]

        metadata, urls = process_sftp_folder(
            mock_sftp,
            "/website",
            "sftp.example.com",
            ["lesson plan"],
            threshold=70,
            download=True,
            output_dir=tmp_path,
            download_classified_only=False,
            pdf_only=False,
        )

        # Should download both files
        assert mock_sftp.get.call_count == 2


class TestProcessSFTPCommand:
    """Tests for the process_sftp CLI command."""

    def test_config_error_exit_code(self, runner: CliRunner, monkeypatch):
        """Test that missing config results in exit code 1."""
        monkeypatch.delenv("SFTP_HOST", raising=False)
        monkeypatch.delenv("SFTP_USER", raising=False)
        monkeypatch.delenv("SFTP_PASSWORD", raising=False)
        monkeypatch.delenv("SFTP_KEY_PATH", raising=False)

        result = runner.invoke(app, ["process-sftp", "test_folder"])

        assert result.exit_code == 1
        assert "Configuration error" in result.output

    def test_outputs_parquet_files(
        self, runner: CliRunner, monkeypatch, tmp_path: Path
    ):
        """Test that parquet files are created."""
        monkeypatch.setenv("SFTP_HOST", "sftp.example.com")
        monkeypatch.setenv("SFTP_USER", "testuser")
        monkeypatch.setenv("SFTP_PASSWORD", "testpass")

        mock_sftp = MagicMock()
        file_entry = MagicMock()
        file_entry.filename = "test.pdf"
        file_entry.st_mode = stat.S_IFREG
        mock_sftp.listdir_attr.return_value = [file_entry]

        with patch("cc_content_classification.cmd.sftp_connection") as mock_conn:
            mock_conn.return_value.__enter__ = MagicMock(return_value=mock_sftp)
            mock_conn.return_value.__exit__ = MagicMock(return_value=False)

            result = runner.invoke(
                app,
                [
                    "process-sftp",
                    "--output-dir",
                    str(tmp_path),
                    "test_folder",
                ],
            )

        assert result.exit_code == 0, f"Command failed: {result.output}"
        assert (tmp_path / "test_folder.metadata.parquet").exists()
        assert (tmp_path / "test_folder.urls.parquet").exists()

    def test_metadata_parquet_structure(
        self, runner: CliRunner, monkeypatch, tmp_path: Path
    ):
        """Test that metadata parquet has expected columns."""
        monkeypatch.setenv("SFTP_HOST", "sftp.example.com")
        monkeypatch.setenv("SFTP_USER", "testuser")
        monkeypatch.setenv("SFTP_PASSWORD", "testpass")

        mock_sftp = MagicMock()
        file_entry = MagicMock()
        file_entry.filename = "lesson_plan.pdf"
        file_entry.st_mode = stat.S_IFREG
        mock_sftp.listdir_attr.return_value = [file_entry]

        with patch("cc_content_classification.cmd.sftp_connection") as mock_conn:
            mock_conn.return_value.__enter__ = MagicMock(return_value=mock_sftp)
            mock_conn.return_value.__exit__ = MagicMock(return_value=False)

            result = runner.invoke(
                app,
                [
                    "process-sftp",
                    "--output-dir",
                    str(tmp_path),
                    "test_folder",
                ],
            )

        assert result.exit_code == 0, f"Command failed: {result.output}"
        df = pd.read_parquet(tmp_path / "test_folder.metadata.parquet")

        expected_columns = [
            "_id",
            "website",
            "file_path",
            "file_name",
            "parent_folders",
            "file_ext",
            "content_category",
            "match_score",
            "matched_text",
        ]
        for col in expected_columns:
            assert col in df.columns

    def test_urls_parquet_structure(
        self, runner: CliRunner, monkeypatch, tmp_path: Path
    ):
        """Test that URLs parquet has expected columns."""
        monkeypatch.setenv("SFTP_HOST", "sftp.example.com")
        monkeypatch.setenv("SFTP_USER", "testuser")
        monkeypatch.setenv("SFTP_PASSWORD", "testpass")

        mock_sftp = MagicMock()
        file_entry = MagicMock()
        file_entry.filename = "test.pdf"
        file_entry.st_mode = stat.S_IFREG
        mock_sftp.listdir_attr.return_value = [file_entry]

        with patch("cc_content_classification.cmd.sftp_connection") as mock_conn:
            mock_conn.return_value.__enter__ = MagicMock(return_value=mock_sftp)
            mock_conn.return_value.__exit__ = MagicMock(return_value=False)

            result = runner.invoke(
                app,
                [
                    "process-sftp",
                    "--output-dir",
                    str(tmp_path),
                    "test_folder",
                ],
            )

        assert result.exit_code == 0, f"Command failed: {result.output}"
        df = pd.read_parquet(tmp_path / "test_folder.urls.parquet")

        expected_columns = [
            "_id",
            "url",
            "is_zip",
            "file_ext",
            "content_category",
            "duplicates",
            "local_path",
        ]
        for col in expected_columns:
            assert col in df.columns

    def test_classification_in_output(
        self, runner: CliRunner, monkeypatch, tmp_path: Path
    ):
        """Test that classification counts are shown in output."""
        monkeypatch.setenv("SFTP_HOST", "sftp.example.com")
        monkeypatch.setenv("SFTP_USER", "testuser")
        monkeypatch.setenv("SFTP_PASSWORD", "testpass")

        mock_sftp = MagicMock()
        file_entry = MagicMock()
        file_entry.filename = "lesson_plan.pdf"
        file_entry.st_mode = stat.S_IFREG
        mock_sftp.listdir_attr.return_value = [file_entry]

        with patch("cc_content_classification.cmd.sftp_connection") as mock_conn:
            mock_conn.return_value.__enter__ = MagicMock(return_value=mock_sftp)
            mock_conn.return_value.__exit__ = MagicMock(return_value=False)

            result = runner.invoke(
                app,
                [
                    "process-sftp",
                    "--output-dir",
                    str(tmp_path),
                    "--threshold",
                    "70",
                    "test_folder",
                ],
            )

        assert result.exit_code == 0, f"Command failed: {result.output}"
        assert "Found 1 files" in result.output
        assert "Total files: 1" in result.output
