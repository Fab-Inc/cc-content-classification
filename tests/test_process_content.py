"""Test cases for the process_content command."""

import json
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from cc_content_classification.cmd import app


@pytest.fixture
def runner() -> CliRunner:
    """Fixture for invoking command-line interfaces."""
    return CliRunner()


@pytest.fixture
def sample_jsonl(tmp_path: Path) -> Path:
    """Create a sample JSONL file for testing."""
    fixture_path = Path(__file__).parent / "fixtures" / "sample_data.json"
    with open(fixture_path) as f:
        data = json.load(f)

    jsonl_file = tmp_path / "test_sample.jsonl"
    with open(jsonl_file, "w") as f:
        json.dump(data, f)

    return jsonl_file


def test_process_content_single_file(
    runner: CliRunner, sample_jsonl: Path, tmp_path: Path
):
    """Test processing a single JSONL file."""
    output_dir = tmp_path / "output"

    result = runner.invoke(
        app,
        [
            "process-content",
            "--output-dir",
            str(output_dir),
            str(sample_jsonl),
        ],
    )

    assert result.exit_code == 0
    assert "Processing test_sample.jsonl" in result.stdout

    # Check metadata parquet exists
    metadata_file = output_dir / "test_sample.metadata.parquet"
    assert metadata_file.exists()

    # Check URLs parquet exists
    urls_file = output_dir / "test_sample.urls.parquet"
    assert urls_file.exists()


def test_process_content_classification(
    runner: CliRunner, sample_jsonl: Path, tmp_path: Path
):
    """Test that content is classified correctly."""
    output_dir = tmp_path / "output"

    result = runner.invoke(
        app,
        [
            "process-content",
            "--output-dir",
            str(output_dir),
            str(sample_jsonl),
        ],
    )

    assert result.exit_code == 0

    # Verify classification counts in output
    assert "lesson plan: 2" in result.stdout  # test001 and test005
    assert "storybook: 1" in result.stdout  # test002
    assert "textbook: 1" in result.stdout  # test003
    assert "Unclassified: 1" in result.stdout  # test004


def test_metadata_parquet_structure(
    runner: CliRunner, sample_jsonl: Path, tmp_path: Path
):
    """Test that metadata parquet has expected structure."""
    output_dir = tmp_path / "output"

    runner.invoke(
        app,
        [
            "process-content",
            "--output-dir",
            str(output_dir),
            str(sample_jsonl),
        ],
    )

    metadata_file = output_dir / "test_sample.metadata.parquet"
    df = pd.read_parquet(metadata_file)

    # Check shape
    assert len(df) == 5  # 5 documents in sample

    # Check required columns exist
    required_columns = ["_id", "website", "contentId", "__v", "status", "title", "url"]
    for col in required_columns:
        assert col in df.columns

    # Check specific values
    assert df[df["_id"] == "test001"]["title"].iloc[0] == (
        "Mathematics Lesson Plan Grade 1"
    )
    assert df[df["_id"] == "test002"]["contentId"].iloc[0] == "storybook-adventure-1"


def test_urls_parquet_structure(runner: CliRunner, sample_jsonl: Path, tmp_path: Path):
    """Test that URLs parquet has expected structure."""
    output_dir = tmp_path / "output"

    runner.invoke(
        app,
        [
            "process-content",
            "--output-dir",
            str(output_dir),
            str(sample_jsonl),
        ],
    )

    urls_file = output_dir / "test_sample.urls.parquet"
    df = pd.read_parquet(urls_file)

    # Check required columns
    required_columns = [
        "_id",
        "url",
        "is_archive",
        "file_ext",
        "content_category",
        "duplicates",
        "local_path",
    ]
    for col in required_columns:
        assert col in df.columns

    # Test that we have multiple URLs (test003 has 2 URLs)
    assert len(df) >= 5

    # Check specific URL properties
    zip_row = df[df["_id"] == "test005"]
    assert len(zip_row) > 0
    assert zip_row["is_archive"].iloc[0]
    assert zip_row["file_ext"].iloc[0] == "zip"
    assert zip_row["content_category"].iloc[0] == "lesson plan"

    # Check PDF file extension
    pdf_rows = df[df["file_ext"] == "pdf"]
    assert len(pdf_rows) > 0


def test_custom_categories_and_threshold(
    runner: CliRunner, sample_jsonl: Path, tmp_path: Path
):
    """Test processing with custom categories and threshold."""
    output_dir = tmp_path / "output"

    result = runner.invoke(
        app,
        [
            "process-content",
            "--output-dir",
            str(output_dir),
            "--categories",
            "lesson plan",
            "--threshold",
            "90",
            str(sample_jsonl),
        ],
    )

    assert result.exit_code == 0

    # Should only see lesson plan category
    assert "lesson plan:" in result.stdout


def test_process_all_files(runner: CliRunner, tmp_path: Path):
    """Test processing all JSONL files in a directory."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    output_dir = tmp_path / "output"

    # Create two JSONL files
    fixture_path = Path(__file__).parent / "fixtures" / "sample_data.json"
    with open(fixture_path) as f:
        data = json.load(f)

    for i in range(2):
        jsonl_file = data_dir / f"test_{i}.jsonl"
        with open(jsonl_file, "w") as f:
            json.dump(data, f)

    result = runner.invoke(
        app,
        [
            "process-content",
            "--all",
            "--data-dir",
            str(data_dir),
            "--output-dir",
            str(output_dir),
        ],
    )

    assert result.exit_code == 0
    assert "Processing test_0.jsonl" in result.stdout
    assert "Processing test_1.jsonl" in result.stdout

    # Check both outputs exist
    assert (output_dir / "test_0.metadata.parquet").exists()
    assert (output_dir / "test_0.urls.parquet").exists()
    assert (output_dir / "test_1.metadata.parquet").exists()
    assert (output_dir / "test_1.urls.parquet").exists()


def test_no_jsonl_files_error(runner: CliRunner, tmp_path: Path):
    """Test error when no JSONL files found."""
    data_dir = tmp_path / "empty_data"
    data_dir.mkdir()
    output_dir = tmp_path / "output"

    result = runner.invoke(
        app,
        [
            "process-content",
            "--all",
            "--data-dir",
            str(data_dir),
            "--output-dir",
            str(output_dir),
        ],
    )

    assert result.exit_code == 1
    assert "No JSONL files found" in result.stdout


def test_missing_file_or_all_flag_error(runner: CliRunner):
    """Test error when neither file nor --all flag is provided."""
    result = runner.invoke(app, ["process-content"])

    assert result.exit_code == 1
    assert "Must specify either a JSONL file or use --all flag" in result.stdout


def test_content_category_assignment(
    runner: CliRunner, sample_jsonl: Path, tmp_path: Path
):
    """Test that content categories are correctly assigned in parquet files."""
    output_dir = tmp_path / "output"

    runner.invoke(
        app,
        [
            "process-content",
            "--output-dir",
            str(output_dir),
            str(sample_jsonl),
        ],
    )

    urls_file = output_dir / "test_sample.urls.parquet"
    df = pd.read_parquet(urls_file)

    # Check category assignments
    lesson_plan_urls = df[df["content_category"] == "lesson plan"]
    assert len(lesson_plan_urls) == 2  # test001 and test005

    storybook_urls = df[df["content_category"] == "storybook"]
    assert len(storybook_urls) == 1  # test002

    textbook_urls = df[df["content_category"] == "textbook"]
    assert len(textbook_urls) == 2  # test003 has 2 URLs

    # test004 URL is not in Azure storage, so it's not included in URLs parquet
    unclassed_urls = df[df["content_category"].isna()]
    assert len(unclassed_urls) == 1  # test004


def test_multiple_urls_per_document(
    runner: CliRunner, sample_jsonl: Path, tmp_path: Path
):
    """Test that documents with multiple URLs are handled correctly."""
    output_dir = tmp_path / "output"

    runner.invoke(
        app,
        [
            "process-content",
            "--output-dir",
            str(output_dir),
            str(sample_jsonl),
        ],
    )

    urls_file = output_dir / "test_sample.urls.parquet"
    df = pd.read_parquet(urls_file)

    # test003 has 2 URLs in storageResourceFile array
    test003_urls = df[df["_id"] == "test003"]
    assert len(test003_urls) == 2

    # Both should have the same category
    assert all(test003_urls["content_category"] == "textbook")
