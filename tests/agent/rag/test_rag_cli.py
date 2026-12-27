"""Unit tests for the lms-rag CLI."""

from contextlib import contextmanager
from pathlib import Path
from typing import Self

import pytest
from sqlalchemy.exc import OperationalError
from typer.testing import CliRunner

from lms.agent.rag import cli
from lms.agent.rag.embed import FakeEmbedder
from lms.agent.rag.ingest import IngestError, IngestResult


class _FakeTransaction:
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class _FakeSession:
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def begin(self) -> _FakeTransaction:
        return _FakeTransaction()


def test_cli_ingest_invokes_ingest_path_and_prints_summary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, command_traces
) -> None:
    pack_file = tmp_path / "pack.json"
    pack_file.write_text("{}", encoding="utf-8")
    captured: dict[str, object] = {}

    def fake_ingest_path(
        session: object,
        embedder: object,
        *,
        course_id: int,
        pack_path: Path,
        solutions_path: Path | None = None,
    ) -> IngestResult:
        captured["embedder"] = embedder
        captured["course_id"] = course_id
        captured["pack_path"] = pack_path
        captured["solutions_path"] = solutions_path
        return IngestResult(
            course_id=course_id,
            total_chunks=5,
            inserted=3,
            deleted=1,
            unchanged=2,
            embed_calls=1,
        )

    @contextmanager
    def fake_get_session():
        yield _FakeSession()

    monkeypatch.setattr(cli, "get_session", fake_get_session)
    monkeypatch.setattr(cli, "ingest_path", fake_ingest_path)

    runner = CliRunner()
    result = runner.invoke(
        cli.app,
        ["ingest", "--pack", str(pack_file), "--course", "12", "--fake-embedder"],
    )

    assert result.exit_code == 0
    assert isinstance(captured["embedder"], FakeEmbedder)
    assert captured["course_id"] == 12
    assert captured["pack_path"] == pack_file
    [trace] = command_traces
    assert trace.agent == "rag_ingest" and trace.fields["courseid"] == 12
    assert trace.status == "ok" and [item.name for item in trace.spans] == [
        "rag.ingest"
    ]
    assert "tổng 5 chunk" in result.stdout
    assert "thêm 3, giữ nguyên 2, xoá 1" in result.stdout


def test_cli_ingest_reports_ingest_and_db_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, command_traces
) -> None:
    runner = CliRunner()

    monkeypatch.setattr(cli, "get_session", lambda: _FakeSession())
    monkeypatch.setattr(
        cli,
        "ingest_path",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            IngestError("Không tìm thấy tệp")
        ),
    )
    bad_pack = runner.invoke(
        cli.app,
        [
            "ingest",
            "--pack",
            str(tmp_path / "missing.json"),
            "--course",
            "12",
            "--fake-embedder",
        ],
    )
    assert bad_pack.exit_code == 1
    [bad_trace] = command_traces
    assert bad_trace.status == bad_trace.spans[0].status == "error"
    assert bad_trace.error_type == bad_trace.spans[0].error_type == "IngestError"
    assert "Không tìm thấy tệp" in bad_pack.output

    monkeypatch.setattr(
        cli,
        "ingest_path",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            OperationalError("SELECT 1", {}, Exception("down"))
        ),
    )
    db_fail = runner.invoke(
        cli.app,
        ["ingest", "--pack", str(tmp_path), "--course", "12", "--fake-embedder"],
    )
    assert db_fail.exit_code == 1
    assert command_traces[-1].error_type == "OperationalError"
    assert "Lỗi cơ sở dữ liệu" in db_fail.output
