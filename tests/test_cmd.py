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
    assert "Process JSONL files for content matching" in result.stdout
