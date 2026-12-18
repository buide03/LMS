import json
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import Mock

import typer
from typer.testing import CliRunner

from evals.rag import current_section_threshold as calibration
from evals.rag.ontap_eval import Query
from lms.agent.rag.retrieve import LessonRef, RetrievedChunk

QUERY = Query("OT01", "Tỉ lệ thức là gì?", "ontap-lt.C1.L2", "ti-le-thuc", "")


def chunk(lesson_id, anchor, score, source_type="theory"):
    return RetrievedChunk(
        1, lesson_id, source_type, "", score, LessonRef("section", None, anchor, "Mục")
    )


def test_score_query_uses_a_same_lesson_neighbor_and_only_top_five_theory():
    hits = [
        chunk("ontap-lt.C1.L1", QUERY.anchor, 0.9),
        chunk(QUERY.lesson_id, QUERY.anchor, 0.86, "example"),
        chunk(QUERY.lesson_id, QUERY.anchor, 0.72),
        chunk(QUERY.lesson_id, "first", 0.32),
        chunk(QUERY.lesson_id, "next", 0.0),
        chunk(QUERY.lesson_id, "late", 0.3),
    ]
    assert calibration.score_query(QUERY, ["first", QUERY.anchor, "next"], hits) == (
        calibration.QueryScores(QUERY, 0.72, "next", 0.0)
    )
    assert calibration.score_query(QUERY, ["first", QUERY.anchor], hits) == (
        calibration.QueryScores(QUERY, 0.72, "first", 0.32)
    )
    assert calibration.score_query(QUERY, [QUERY.anchor, "late"], hits) == (
        calibration.QueryScores(QUERY, 0.72, "late", None)
    )
    assert calibration.score_query(QUERY, [QUERY.anchor], []) == (
        calibration.QueryScores(QUERY, None, None, None)
    )


def test_summarize_and_recommend_use_inclusive_thresholds_and_count_misses():
    rows = calibration.summarize(
        [
            calibration.QueryScores(QUERY, 0.2, "other", 0.25),
            calibration.QueryScores(QUERY, 0.3, "other", 0.4),
            calibration.QueryScores(QUERY, 0.5, "other", None),
            calibration.QueryScores(QUERY, None, "other", 0.0),
            calibration.QueryScores(QUERY, None, None, None),
        ]
    )
    assert [row.threshold for row in rows] == [0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]
    assert rows[:5] == [
        calibration.ThresholdMetrics(0.2, 0.6, 0.6, 2),
        calibration.ThresholdMetrics(0.3, 2 / 3, 0.4, 1),
        calibration.ThresholdMetrics(0.4, 0.5, 0.2, 1),
        calibration.ThresholdMetrics(0.5, 1, 0.2, 0),
        calibration.ThresholdMetrics(0.6, 0, 0, 0),
    ]
    assert calibration.recommend(rows) == 0.5
    assert calibration.recommend(calibration.summarize([])) is None
    assert calibration.recommend([calibration.ThresholdMetrics(0.2, 0.95, 1, 1)]) == 0.2


def test_cli_uses_production_reading_filters_and_writes_scores(tmp_path, monkeypatch):
    packs = tmp_path / "packs"
    packs.mkdir()
    other_lesson = "ontap-lt.C1.L10"
    for lesson_id, anchors in [
        (other_lesson, ["late"]),
        (QUERY.lesson_id, [QUERY.anchor, "other"]),
    ]:
        pack = {
            "lesson_id": lesson_id,
            "book_id": "ontap-lt",
            "grade": 7,
            "chapter": {"no": 1, "title": "Ôn tập"},
            "title": "Bài học",
            "approved_by": "fixture",
            "approved_at": "2026-12-13T00:00:00Z",
            "content_hash": "fixture",
            "sections": [
                {"anchor": anchor, "title": "Mục", "content_md": "Lý thuyết"}
                for anchor in anchors
            ],
        }
        (packs / f"{lesson_id}.json").write_text(json.dumps(pack), encoding="utf-8")
    queries = tmp_path / "queries.json"
    queries.write_text(json.dumps([asdict(QUERY)]), encoding="utf-8")
    monkeypatch.setattr(calibration, "QUERIES", queries)
    monkeypatch.setattr(calibration, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(
        calibration,
        "get_settings",
        lambda: SimpleNamespace(tutor_lesson_pack_dir=packs),
    )
    retrieve = Mock(return_value=[chunk(QUERY.lesson_id, QUERY.anchor, 0.72)])
    monkeypatch.setattr(calibration, "retrieve", retrieve)
    cli = typer.Typer()
    cli.command()(calibration.run)

    result = CliRunner().invoke(cli, ["--courseid", "7"])

    assert result.exit_code == 0, result.exception
    assert "không có trong top 5" in result.output
    assert "Số dẫn sai" in result.output
    retrieve.assert_called_once_with(
        QUERY.query,
        courseid=7,
        scope="prior_lessons",
        source_types=["theory"],
        current_lesson_id=QUERY.lesson_id,
        lesson_order=[QUERY.lesson_id, other_lesson],
        allowed_lesson_ids=[QUERY.lesson_id, other_lesson],
        finished_question_ids=[],
        top_k=5,
    )
    (path,) = (tmp_path / "results").glob("current-section-threshold-7-*.json")
    report = json.loads(path.read_text(encoding="utf-8"))
    assert report["recommended_threshold"] == 0.2
    assert report["fallback_threshold"] is None
    assert "Đề xuất ngưỡng" not in result.output
    assert report["queries"] == [
        asdict(calibration.QueryScores(QUERY, 0.72, "other", None))
    ]

    queries.write_text(
        json.dumps([{**asdict(QUERY), "anchor": "missing"}]), encoding="utf-8"
    )
    retrieve.reset_mock()
    result = CliRunner().invoke(cli, ["--courseid", "7"])
    assert result.exit_code == 2
    assert "TUTOR_LESSON_PACK_DIR" in result.output
    retrieve.assert_not_called()


def test_cli_falls_back_to_lowest_threshold_with_no_more_false_citations(
    tmp_path, monkeypatch
):
    second_query = replace(QUERY, id="OT02", query="Nhận biết tỉ lệ thức thế nào?")
    queries = tmp_path / "queries.json"
    queries.write_text(
        json.dumps([asdict(QUERY), asdict(second_query)]), encoding="utf-8"
    )
    monkeypatch.setattr(calibration, "QUERIES", queries)
    monkeypatch.setattr(calibration, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(
        calibration,
        "get_settings",
        lambda: SimpleNamespace(tutor_lesson_pack_dir=tmp_path),
    )
    monkeypatch.setattr(
        calibration,
        "lesson_sections",
        lambda _: {QUERY.lesson_id: [QUERY.anchor, "other"]},
    )
    monkeypatch.setattr(
        calibration,
        "retrieve",
        Mock(
            side_effect=[
                [
                    chunk(QUERY.lesson_id, QUERY.anchor, 0.72),
                    chunk(QUERY.lesson_id, "other", 0.65),
                ],
                [
                    chunk(QUERY.lesson_id, QUERY.anchor, 0.92),
                    chunk(QUERY.lesson_id, "other", 0.91),
                ],
            ]
        ),
    )
    cli = typer.Typer()
    cli.command()(calibration.run)

    result = CliRunner().invoke(cli, ["--courseid", "7"])

    assert result.exit_code == 0, result.exception
    assert "Không có ngưỡng đạt precision 95%." in result.output
    assert "Đề xuất ngưỡng 0.7" in result.output
    assert "ngưỡng chung 0.8 (1 mẫu)" in result.output
    (path,) = (tmp_path / "results").glob("current-section-threshold-7-*.json")
    report = json.loads(path.read_text(encoding="utf-8"))
    assert report["recommended_threshold"] is None
    assert report["fallback_threshold"] == 0.7
