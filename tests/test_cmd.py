"""Test cases for the __main__ module."""

import pytest
import typer
from typer.testing import CliRunner

from cc_content_classification.cmd import app, main


@pytest.fixture
def runner() -> CliRunner:
    """Fixture for invoking command-line interfaces."""
    return CliRunner()


def test_main_succeeds(runner: CliRunner) -> None:
    """It exits with a status code of zero."""
    result = runner.invoke(app)
    assert result.exit_code == 0
    app_cust = typer.Typer()
    app_cust.command()(main)
    result = runner.invoke(app_cust)
    assert result.exit_code == 0
