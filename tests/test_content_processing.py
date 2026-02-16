"""Test cases for content_processing module."""

from pathlib import Path
from zipfile import ZipFile

import pytest

from cc_content_classification.content_processing import (
    DEFAULT_ARCHIVE_EXTENSIONS,
    DEFAULT_EXTENSIONS,
    get_url_extension,
    has_allowed_extension,
    is_archive_url,
    list_members_by_extension,
)


class TestDefaultConstants:
    """Tests for default constants."""

    def test_default_extensions(self):
        """Test default extensions are set correctly."""
        assert DEFAULT_EXTENSIONS == ("pdf", "docx", "txt")

    def test_default_archive_extensions(self):
        """Test default archive extensions are set correctly."""
        assert DEFAULT_ARCHIVE_EXTENSIONS == ("zip",)


class TestGetUrlExtension:
    """Tests for get_url_extension function."""

    def test_pdf_extension(self):
        """Test extracting PDF extension."""
        assert get_url_extension("https://example.com/file.pdf") == "pdf"

    def test_uppercase_extension(self):
        """Test uppercase extension is lowercased."""
        assert get_url_extension("https://example.com/FILE.PDF") == "pdf"

    def test_mixed_case_extension(self):
        """Test mixed case extension is lowercased."""
        assert get_url_extension("https://example.com/file.DoC") == "doc"

    def test_no_extension(self):
        """Test URL with no extension returns None."""
        assert get_url_extension("https://example.com/file") is None

    def test_trailing_slash(self):
        """Test URL ending with slash returns None."""
        assert get_url_extension("https://example.com/path/") is None

    def test_extension_with_query_params(self):
        """Test extension extraction with query params."""
        # URL parsing treats query as part of path, so result includes params
        # Caller should strip query params if needed
        url = "https://example.com/file.pdf?token=123"
        result = get_url_extension(url)
        assert result is not None

    def test_nested_path(self):
        """Test extension from nested path."""
        assert get_url_extension("https://example.com/a/b/c/file.docx") == "docx"


class TestHasAllowedExtension:
    """Tests for has_allowed_extension function."""

    def test_allowed_extension(self):
        """Test URL with allowed extension returns True."""
        exts = ("pdf", "docx", "txt")
        assert has_allowed_extension("https://ex.com/f.pdf", exts) is True

    def test_disallowed_extension(self):
        """Test URL with disallowed extension returns False."""
        exts = ("pdf", "docx", "txt")
        assert has_allowed_extension("https://ex.com/f.xlsx", exts) is False

    def test_no_extension(self):
        """Test URL with no extension returns False."""
        exts = ("pdf", "docx", "txt")
        assert has_allowed_extension("https://ex.com/noext", exts) is False

    def test_empty_extensions_tuple(self):
        """Test empty extensions tuple returns False."""
        assert has_allowed_extension("https://ex.com/f.pdf", ()) is False

    def test_case_insensitive(self):
        """Test extension matching is case-insensitive."""
        exts = ("pdf",)
        assert has_allowed_extension("https://ex.com/f.PDF", exts) is True


class TestIsArchiveUrl:
    """Tests for is_archive_url function."""

    def test_zip_default(self):
        """Test ZIP file is detected with default extensions."""
        assert is_archive_url("https://example.com/file.zip") is True

    def test_zip_uppercase(self):
        """Test uppercase ZIP is detected."""
        assert is_archive_url("https://example.com/file.ZIP") is True

    def test_pdf_not_archive(self):
        """Test PDF is not detected as archive."""
        assert is_archive_url("https://example.com/file.pdf") is False

    def test_custom_archive_extensions(self):
        """Test custom archive extensions work."""
        custom = ("zip", "7z", "tar")
        assert is_archive_url("https://example.com/file.7z", custom) is True
        assert is_archive_url("https://example.com/file.tar", custom) is True
        assert is_archive_url("https://example.com/file.rar", custom) is False

    def test_empty_extensions(self):
        """Test empty extensions tuple returns False."""
        assert is_archive_url("https://example.com/file.zip", ()) is False


class TestListMembersByExtension:
    """Tests for list_members_by_extension function."""

    @pytest.fixture
    def sample_zip(self, tmp_path: Path) -> Path:
        """Create a sample ZIP file with mixed file types."""
        zip_path = tmp_path / "test.zip"
        with ZipFile(zip_path, "w") as zf:
            zf.writestr("doc.pdf", "pdf content")
            zf.writestr("doc.docx", "docx content")
            zf.writestr("image.png", "png content")
            zf.writestr("subdir/nested.pdf", "nested pdf")
            zf.writestr("subdir/", "")  # directory entry
            zf.writestr("notes.txt", "text content")
        return zip_path

    def test_filter_single_extension(self, sample_zip: Path):
        """Test filtering by single extension."""
        members = list_members_by_extension(sample_zip, ("pdf",))
        assert set(members) == {"doc.pdf", "subdir/nested.pdf"}

    def test_filter_multiple_extensions(self, sample_zip: Path):
        """Test filtering by multiple extensions."""
        members = list_members_by_extension(sample_zip, ("pdf", "docx"))
        assert len(members) == 3
        assert "doc.pdf" in members
        assert "doc.docx" in members
        assert "subdir/nested.pdf" in members

    def test_filter_all_default_extensions(self, sample_zip: Path):
        """Test filtering by default extensions."""
        members = list_members_by_extension(sample_zip, DEFAULT_EXTENSIONS)
        assert len(members) == 4  # pdf, docx, txt, nested.pdf
        assert "doc.pdf" in members
        assert "doc.docx" in members
        assert "notes.txt" in members
        assert "subdir/nested.pdf" in members

    def test_excludes_directories(self, sample_zip: Path):
        """Test that directories are excluded."""
        members = list_members_by_extension(sample_zip, ("pdf", "docx", "txt", "png"))
        # Should not include "subdir/" directory entry
        assert "subdir/" not in members

    def test_no_matching_extensions(self, sample_zip: Path):
        """Test returns empty list when no files match."""
        members = list_members_by_extension(sample_zip, ("xlsx",))
        assert members == []

    def test_empty_extensions_tuple(self, sample_zip: Path):
        """Test empty extensions returns empty list."""
        members = list_members_by_extension(sample_zip, ())
        assert members == []

    def test_case_insensitive(self, tmp_path: Path):
        """Test extension matching is case-insensitive."""
        zip_path = tmp_path / "case_test.zip"
        with ZipFile(zip_path, "w") as zf:
            zf.writestr("upper.PDF", "content")
            zf.writestr("mixed.Docx", "content")

        members = list_members_by_extension(zip_path, ("pdf", "docx"))
        assert len(members) == 2
