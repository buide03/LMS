import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evals import run_evals
from evals.analytics import analytics_eval
from lms.agent.analytics.grounding import fallback
from lms.content.schemas import Block, PageBlocks
from lms.core import llm


def _make_block(
    page_no: int,
    idx: int,
    *,
    kind: str = "paragraph",
    heading_level: int | None = None,
    label: str | None = None,
    text_md: str = "",
) -> Block:
    return Block(
        id=f"p{page_no:04}-b{idx:02}",
        kind=kind,  # type: ignore[arg-type]
        heading_level=heading_level,  # type: ignore[arg-type]
        label=label,
        text_md=text_md,
        alt_text=None,
        bbox=None,
        confidence="high",
    )


def _write_gold(
    data_dir: Path, book_id: str, page_no: int, body: str, *, status: str
) -> None:
    gold_dir = data_dir / "eval" / "ocr_gold" / book_id
    gold_dir.mkdir(parents=True, exist_ok=True)
    content = (
        "---\n"
        f"book_id: {book_id}\n"
        f"page_no: {page_no}\n"
        f"status: {status}\n"
        "---\n\n"
        f"{body}\n"
    )
    (gold_dir / f"p{page_no:04}.md").write_text(content, encoding="utf-8")


def _write_ocr(data_dir: Path, book_id: str, page_no: int, blocks: list[Block]) -> None:
    ocr_dir = data_dir / "work" / book_id / "ocr"
    ocr_dir.mkdir(parents=True, exist_ok=True)
    page = PageBlocks(
        page_no=page_no,
        page_type="content",
        printed_page_label=str(page_no),
        continues_from_previous=False,
        blocks=blocks,
        notes=None,
    )
    (ocr_dir / f"p{page_no:04}.json").write_text(
        page.model_dump_json(indent=2), encoding="utf-8"
    )


def test_runner_skips_with_warning_when_no_verified_gold(tmp_path: Path) -> None:
    _write_gold(tmp_path, "toan9-syn", 1, "# Nháp\nChưa duyệt", status="draft")

    result = CliRunner().invoke(
        run_evals.app,
        [
            "--suite",
            "content",
            "--data-dir",
            str(tmp_path),
            "--results-dir",
            str(tmp_path / "results"),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Cảnh báo" in result.output
    assert "bỏ qua" in result.output


def test_runner_exits_nonzero_when_below_threshold(tmp_path: Path) -> None:
    book_id = "toan9-syn"
    _write_gold(
        tmp_path,
        book_id,
        1,
        "# Chương I\n**HĐ1** Tính giá trị biểu thức $x + 1$.",
        status="verified",
    )
    _write_ocr(
        tmp_path,
        book_id,
        1,
        [
            _make_block(1, 1, kind="heading", heading_level=1, text_md="CHƯƠNG I"),
            _make_block(
                1,
                2,
                kind="activity",
                label="HĐ1",
                text_md="**HĐ1** Nội dung sai rất nhiều chữ để CER vượt ngưỡng $x + 2$.",
            ),
        ],
    )

    results_dir = tmp_path / "results"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals.run_evals",
            "--suite",
            "content",
            "--data-dir",
            str(tmp_path),
            "--results-dir",
            str(results_dir),
        ],
        check=False,
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "cp1252"},
    )
    assert proc.returncode != 0
    assert "KHÔNG ĐẠT" in proc.stdout
    assert "lỗi tệ nhất:" in proc.stdout
    assert len(list(results_dir.glob("*.json"))) == 1


def test_runner_exits_zero_when_passing_and_all_suite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TUTOR_EVAL_LIVE", raising=False)
    monkeypatch.setattr(run_evals, "run_rag_eval", lambda **_: None)
    book_id = "toan9-syn"
    _write_gold(
        tmp_path,
        book_id,
        1,
        "# CHƯƠNG I\n**HĐ1** Tính $x + 1$.",
        status="verified",
    )
    _write_ocr(
        tmp_path,
        book_id,
        1,
        [
            _make_block(1, 1, kind="heading", heading_level=1, text_md="CHƯƠNG I"),
            _make_block(
                1, 2, kind="activity", label="HĐ1", text_md="**HĐ1** Tính $x+1$."
            ),
        ],
    )

    results_dir = tmp_path / "results"
    result = CliRunner().invoke(
        run_evals.app,
        [
            "--suite",
            "all",
            "--data-dir",
            str(tmp_path),
            "--results-dir",
            str(results_dir),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "ĐẠT" in result.output
    assert "Analytics (passed)" in result.output
    assert len(list(results_dir.glob("*.json"))) == 2


def test_runner_reports_analytics_results(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        run_evals.app,
        ["--suite", "analytics", "--results-dir", str(tmp_path)],
    )
    assert result.exit_code == 0, result.output
    stats = json.loads((tmp_path / "analytics.json").read_text(encoding="utf-8"))
    assert stats == {
        "classes": 20,
        "metrics_and_rules": 1,
        "critical_recall": 1,
        "alert_precision": 1,
        "reports": 50,
        "grounded_reports": 1,
        "rejected_invalid_reports": 40,
        "status": "passed",
        "quality_score": None,
    }


def test_runner_exits_nonzero_when_analytics_fails(monkeypatch) -> None:
    reference = run_evals.run_analytics_eval()
    monkeypatch.setattr(
        run_evals, "run_analytics_eval", lambda **_: replace(reference, status="failed")
    )
    result = CliRunner().invoke(run_evals.app, ["--suite", "analytics"])
    assert result.exit_code == 1
    assert "Analytics (failed)" in result.output


@pytest.mark.parametrize("score,status", [(4, 0), (3, 1), (6, 1)])
def test_analytics_live_judge_uses_synthetic_reports(
    monkeypatch, score, status
) -> None:
    judged = []

    def generate(source, *, run_id, issues=None):
        template = fallback(source, insufficient=True)
        if run_id == "analytics-eval-1":
            if issues:
                raise llm.LLMParseError("malformed")
            return template.model_copy(update={"class_summary": "Có 9999 học sinh."})
        return template

    def parse(task, *, messages, output_model, ref, **kwargs):
        assert task == "eval_judge" and ref.startswith("analytics-eval-")
        text = messages[0].parts[0].text
        assert "9999" not in text and "Nguyễn An Bình" not in text
        judged.append(ref)
        return output_model(usefulness=score, neutrality=score, actionability=score)

    monkeypatch.setattr(analytics_eval, "generate", generate)
    monkeypatch.setattr(llm, "parse", parse)
    result = CliRunner().invoke(
        run_evals.app, ["--suite", "analytics", "--analytics-live"]
    )
    assert result.exit_code == status, result.output
    assert len(judged) == (1 if score == 6 else 20)
    if score != 6:
        assert f"Chất lượng báo cáo {score:.2f}/5" in result.output
