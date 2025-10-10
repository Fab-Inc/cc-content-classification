"""Command-line interface."""

import typer

app = typer.Typer()


@app.command()
def main() -> None:
    """Cc Content Classification."""


if __name__ == "__main__":
    app()  # pragma: no cover
