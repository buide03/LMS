"""Run maintenance for student memory from the command line."""

import typer

from lms.agent.memory.consolidator import consolidate
from lms.agent.memory.writer import flush_sessions
from lms.core.config import get_settings

app = typer.Typer(no_args_is_help=True)


@app.command("consolidate")
def consolidate_command() -> None:
    typer.echo(f"Archived {consolidate()} memories.")


@app.command("flush-sessions")
def flush_command(limit: int = typer.Option(25, min=1)) -> None:
    typer.echo(
        f"Finalized {flush_sessions(get_settings().tutor_lesson_pack_dir, limit=limit)} sessions."
    )


def main() -> None:
    app()
