import json
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from evals.rag import ontap_eval
from lms.agent.rag.retrieve import LessonRef, RetrievedChunk


def hit(lesson: str, anchor: str, source_type: str = "theory") -> RetrievedChunk:
    return RetrievedChunk(
        1,
        lesson,
        source_type,
        "Nội dung",
        0.9,
        LessonRef("section", None, anchor, "Mục"),
    )


def test_ontap_metrics_use_lesson_and_anchor_and_count_duplicate_slots():
    query = ontap_eval.Query("OT01", "Câu hỏi", "L1", "A", "Ghi chú")
    first = ontap_eval.score_query(
        query,
        [
            hit("L2", "A"),
            hit("L1", "B"),
            hit("L1", "A"),
            hit("L1", "A"),
            hit("L1", "A", "solution"),
        ],
    )
    late = ontap_eval.score_query(
        query,
        [hit("L2", str(i)) for i in range(5)]
        + [hit("L1", "A"), hit("L1", "A", "solution")],
    )
    miss = ontap_eval.score_query(query, [hit("L2", "A"), hit("L1", ""), hit("L1", "")])
    empty = ontap_eval.score_query(query, [])

    assert [case.rank for case in (first, late, miss, empty)] == [3, 6, None, None]
    assert [case.duplicate_sections_at_5 for case in (first, late, miss, empty)] == [
        2,
        0,
        0,
        0,
    ]
    metrics = ontap_eval.summarize([first, late, miss, empty])
    assert metrics.recall_at_5 == 0.25
    assert metrics.mrr == pytest.approx((1 / 3 + 1 / 6) / 4)
    assert metrics.duplicate_section_rate_at_5 == pytest.approx(2 / 13)
    assert metrics.solution_chunks == 2
    assert not metrics.passed
    assert ontap_eval.summarize([]) == ontap_eval.Metrics(0, 0, 0, 0)


@pytest.mark.parametrize(
    ("metrics", "passed"),
    [
        (ontap_eval.Metrics(0.85, 0.7, 0, 0), True),
        (ontap_eval.Metrics(0.8499, 0.7, 0, 0), False),
        (ontap_eval.Metrics(1, 1, 0.01, 0), False),
        (ontap_eval.Metrics(1, 1, 0, 1), False),
    ],
)
def test_ontap_thresholds(metrics, passed):
    assert metrics.passed is passed


@pytest.mark.parametrize("answer_leaks", [False, True])
def test_ontap_cli_uses_reading_filters_and_writes_report(
    tmp_path: Path, monkeypatch, answer_leaks
):
    query_file = tmp_path / "queries.json"
    query_file.write_text(
        json.dumps(
            [
                {
                    "id": "OT01",
                    "query": "câu hỏi",
                    "lesson_id": "L1",
                    "anchor": "A",
                    "note": "Ví dụ",
                }
            ]
        ),
        encoding="utf-8",
    )
    output = tmp_path / "results"
    monkeypatch.setattr(ontap_eval, "QUERIES", query_file)
    monkeypatch.setattr(ontap_eval, "RESULTS", output)

    def retrieve(query, **kwargs):
        assert query == "câu hỏi"
        assert kwargs == {
            "courseid": 42,
            "scope": "whole_course",
            "source_types": ["theory"],
            "finished_question_ids": [],
            "top_k": 7,
        }
        return [hit("L1", "A", "solution" if answer_leaks else "theory")]

    monkeypatch.setattr(ontap_eval, "retrieve", retrieve)
    cli = typer.Typer()
    cli.command()(ontap_eval.run)
    result = CliRunner().invoke(cli, ["--courseid", "42", "--top-k", "7"])
    assert result.exit_code == int(answer_leaks), result.exception
    assert "Trùng mục" in result.output
    (path,) = output.glob("ontap-rag-42-*.json")
    report = json.loads(path.read_text(encoding="utf-8"))
    assert report["passed"] is not answer_leaks
    assert report["metrics"]["solution_chunks"] == int(answer_leaks)
    assert report["queries"][0]["rank"] == 1


def test_ontap_fixture_covers_all_chapters_and_query_variants():
    queries = [
        ontap_eval.Query(**item)
        for item in json.loads(ontap_eval.QUERIES.read_text(encoding="utf-8"))
    ]
    assert len(queries) == len({query.id for query in queries}) == 40
    assert {query.lesson_id.split(".")[1] for query in queries} == {
        f"C{i}" for i in range(1, 8)
    }
    assert sum(query.note.startswith("Chéo bài") for query in queries) >= 5
    assert (
        sum(
            query.note.startswith("Không dấu") and query.query.isascii()
            for query in queries
        )
        >= 3
    )
    assert sum(query.note.startswith("Lỗi chính tả") for query in queries) >= 2
