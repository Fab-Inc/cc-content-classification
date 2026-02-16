"""Test cases for the __main__ module."""

import pytest
from typer.testing import CliRunner

from cc_content_classification.cmd import app


@pytest.fixture
def runner() -> CliRunner:
    """Fixture for invoking command-line interfaces."""
    return CliRunner()


def test_app_help(runner: CliRunner) -> None:
    """It shows help when invoked with --help."""
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "process-content" in result.stdout
    assert "transfer" in result.stdout
    assert "upload-gcs" in result.stdout


def test_transfer_command_help(runner: CliRunner) -> None:
    """Test transfer command shows help."""
    result = runner.invoke(app, ["transfer", "--help"])
    assert result.exit_code == 0
    assert "Transfer files to GCS and generate STS manifests" in result.stdout
    assert "--gcs-bucket" in result.stdout
    assert "--manifest-only" in result.stdout


def test_process_content_help(runner: CliRunner) -> None:
    """Test process-content command shows updated help."""
    result = runner.invoke(app, ["process-content", "--help"])
    assert result.exit_code == 0
    assert "--download-all" in result.stdout
    # Old flag should not exist
    assert "--download-classified-only" not in result.stdout
