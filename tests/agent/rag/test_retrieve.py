import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import BoundedSemaphore, Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError

from lms.agent.rag import retrieve as rag
from lms.agent.rag.embed import BgeM3Embedder, FakeEmbedder
from lms.agent.rag.rerank import BgeRerankerV2M3
from lms.core import tracing


def test_warmup_runs_the_shared_models(monkeypatch: pytest.MonkeyPatch) -> None:
    embed = Mock()
    score = Mock()
    monkeypatch.setattr(rag._EMBEDDER, "embed", embed)
    monkeypatch.setattr(rag._RERANKER, "score", score)

    rag.warmup_models()

    embed.assert_called_once()
    score.assert_called_once()
    (queries,) = embed.call_args.args
    query, passages = score.call_args.args
    assert queries == [query] and query
    assert len(passages) == 1 and passages[0]


def test_rrf_merge_uses_one_based_ranks_and_combines_rankings() -> None:
    assert rag.rrf_merge([[10, 20, 30], [40, 20, 30], []]) == [20, 30, 10, 40]
    assert rag.rrf_merge([[10, 20, 30], [40, 20, 30]], k=1) == [20, 10, 30, 40]
    assert rag.rrf_merge([[], []]) == []


@pytest.mark.parametrize("counts_available", [True, False])
def test_retrieval_traces_parallel_stages_and_cold_load(monkeypatch, counts_available):
    encoder = Mock()
    encoder.encode.return_value = [[0.0] * 1024]
    reranker = Mock()
    reranker.predict.return_value = [0.92]
    monkeypatch.setitem(
        sys.modules,
        "sentence_transformers",
        SimpleNamespace(
            SentenceTransformer=Mock(return_value=encoder),
            CrossEncoder=Mock(return_value=reranker),
        ),
    )
    monkeypatch.setitem(
        sys.modules, "torch", SimpleNamespace(inference_mode=nullcontext)
    )
    monkeypatch.setattr("lms.agent.rag.embed.configure_cpu_threads", lambda: None)
    monkeypatch.setattr("lms.agent.rag.rerank.configure_cpu_threads", lambda: None)
    embedder = BgeM3Embedder()
    cross_encoder = BgeRerankerV2M3()
    private = "Nội dung nguồn riêng tư"

    def candidates(engine, statement):
        assert tracing.current_trace() is trace
        if len(statement.selected_columns) == 2:
            sql = str(statement.compile(dialect=postgresql.dialect()))
            assert "FILTER (WHERE" in sql and "solution_approved" in str(
                statement.compile().params
            )
            assert "content_md" not in sql
            if counts_available:
                return [(2, 1)]
            raise OperationalError(None, None, RuntimeError("private error"))
        return [
            SimpleNamespace(
                id=1,
                lesson_id="one",
                source_type="theory",
                content_md=private,
                answer_bearing=False,
                chunk_metadata={"anchor": "section-one", "kc_codes": ["G7.C1.K1"]},
            )
        ]

    monkeypatch.setattr(rag, "_read_candidates", candidates)
    with tracing.trace_context():
        trace = tracing.start_trace("tutor")
        for _ in range(2):
            hits = rag.retrieve(
                private,
                courseid=1,
                scope="current_lesson",
                current_lesson_id="one",
                finished_question_ids=[],
                engine=Mock(),
                embedder=embedder,
                reranker=cross_encoder,
            )
            assert hits[0].content_md == private

    parents = [step for step in trace.spans if step.name == "rag.retrieve"]
    for index, parent in enumerate(parents):
        children = {
            step.name: step
            for step in trace.spans
            if step.parent_span_id == parent.span_id
        }
        assert set(children) == {
            "rag.embed",
            "rag.fts",
            "rag.vector",
            "rag.rrf",
            "rag.rerank",
        }
        assert children["rag.embed"].attrs["model_loaded"] is bool(index)
        assert children["rag.rerank"].attrs["model_loaded"] is bool(index)
        assert parent.attrs["vector_candidates"] == parent.attrs["fts_candidates"] == 1
        assert ("excluded_scope" in parent.attrs) is counts_available
        if counts_available:
            assert (
                parent.attrs["excluded_scope"],
                parent.attrs["excluded_answer_bearing"],
            ) == (2, 1)
        assert parent.attrs["returned"][0]["chunk_id"] == 1
        assert private not in str(parent.attrs)


@pytest.mark.parametrize("candidate_count", [20, 4, 1])
def test_retrieve_reranks_configured_candidates_and_returns_requested_limit(
    monkeypatch: pytest.MonkeyPatch, candidate_count: int
) -> None:
    rows = [
        SimpleNamespace(
            id=index,
            lesson_id="one",
            source_type="theory",
            content_md=str(index),
            answer_bearing=False,
            chunk_metadata={"title": "Phân số"},
        )
        for index in range(1, 31)
    ]
    monkeypatch.setattr(rag, "_read_candidates", lambda *_: rows)
    monkeypatch.setattr(
        rag,
        "get_settings",
        lambda: SimpleNamespace(
            rag_rerank_candidates=candidate_count, rag_queue_timeout_s=1
        ),
    )
    reranker = Mock()
    reranker.score.side_effect = lambda query, passages: [
        float(item) for item in passages
    ]
    hits = rag.retrieve(
        "phân số",
        courseid=1,
        scope="whole_course",
        finished_question_ids=[],
        top_k=2,
        engine=Mock(),
        embedder=FakeEmbedder(),
        reranker=reranker,
    )
    reranker.score.assert_called_once_with(
        "phân số", [str(i) for i in range(1, candidate_count + 1)]
    )
    assert [(hit.chunk_id, hit.score) for hit in hits] == [
        (candidate_count, float(candidate_count)),
        (candidate_count - 1, float(candidate_count - 1))
        if candidate_count > 1
        else (2, 0.0),
    ]


@pytest.mark.parametrize("skip_rerank", [False, True])
@pytest.mark.parametrize("other_anchors", [["B", "C", "D"], ["B", "B", "B"]])
def test_retrieve_fills_top_k_with_distinct_theory_sections(
    monkeypatch, skip_rerank, other_anchors
):
    rows = [
        SimpleNamespace(
            id=index,
            lesson_id="lesson",
            source_type="theory",
            content_md=str(index),
            answer_bearing=False,
            chunk_metadata={"anchor": anchor, "section_title": f"Mục {anchor} (tr. 9)"},
        )
        for index, anchor in enumerate(["A", "A", "A", *other_anchors], 1)
    ]
    monkeypatch.setattr(
        rag,
        "_read_candidates",
        lambda _, statement: [(0, 0)] if len(statement.selected_columns) == 2 else rows,
    )
    monkeypatch.setattr(
        rag,
        "get_settings",
        lambda: SimpleNamespace(
            rag_rerank_candidates=6, rag_queue_timeout_s=0 if skip_rerank else 1
        ),
    )
    reranker = Mock()
    reranker.score.return_value = [0.8, 0.9, 0.7, 0.6, 0.5, 0.4]
    with tracing.trace_context():
        trace = tracing.start_trace("tutor")
        hits = rag.retrieve(
            "phân số",
            courseid=1,
            scope="whole_course",
            finished_question_ids=[],
            top_k=3,
            engine=Mock(),
            embedder=FakeEmbedder(),
            reranker=reranker,
        )

    anchors = list(dict.fromkeys(["A", *other_anchors]))[:3]
    assert [hit.lesson_ref.anchor for hit in hits] == anchors
    assert [hit.lesson_ref.title for hit in hits] == [f"Mục {a}" for a in anchors]
    assert [hit.chunk_id for hit in hits] == [1 if skip_rerank else 2, 4, 5][
        : len(anchors)
    ]
    assert hits[0].score == (0 if skip_rerank else 0.9)
    assert reranker.score.call_count == (0 if skip_rerank else 1)
    retrieval = next(step for step in trace.spans if step.name == "rag.retrieve")
    assert retrieval.attrs["deduplicated"] == (2 if len(anchors) == 3 else 4)


def test_retrieve_deduplicates_questions_within_each_lesson_and_source(monkeypatch):
    rows = [
        SimpleNamespace(
            id=index,
            lesson_id=lesson,
            source_type=source,
            question_id=qid,
            content_md="Nội dung",
            answer_bearing=False,
            chunk_metadata={"anchor": anchor},
        )
        for index, (lesson, source, qid, anchor) in enumerate(
            [
                ("L1", "worked_example", "Q1", "A"),
                ("L1", "worked_example", "Q1", "B"),
                ("L1", "worked_example", "Q2", "A"),
                ("L1", "solution", "Q1", "A"),
                ("L1", "solution", "Q1", "A"),
                ("L2", "solution", "Q1", "A"),
                ("L1", "theory", None, None),
                ("L1", "theory", None, ""),
                ("L1", "theory", None, "A"),
                ("L2", "theory", None, "A"),
            ],
            1,
        )
    ]
    monkeypatch.setattr(rag, "_read_candidates", lambda *_: rows)
    reranker = Mock()
    reranker.score.return_value = [1.0] * len(rows)
    hits = rag.retrieve(
        "phân số",
        courseid=1,
        scope="whole_course",
        finished_question_ids=["Q1"],
        top_k=10,
        engine=Mock(),
        embedder=FakeEmbedder(),
        reranker=reranker,
    )
    assert [hit.chunk_id for hit in hits] == [1, 3, 4, 6, 7, 8, 9, 10]


@pytest.mark.parametrize("overloaded_stage", ["embed", "rerank"])
def test_queue_timeout_keeps_rrf_order_and_records_skipped(
    monkeypatch, overloaded_stage
):
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(rag, "model_slots", slots)
    monkeypatch.setattr(
        rag,
        "get_settings",
        lambda: SimpleNamespace(rag_rerank_candidates=20, rag_queue_timeout_s=0.01),
    )
    if overloaded_stage == "embed":
        monkeypatch.setattr(rag, "monotonic", Mock(side_effect=[0, 0.02]))
    rows = {
        chunk_id: SimpleNamespace(
            id=chunk_id,
            lesson_id="one",
            source_type="theory",
            content_md=str(chunk_id),
            answer_bearing=False,
            chunk_metadata={},
        )
        for chunk_id in (1, 2, 3)
    }
    occupied = False

    def read_candidates(engine, statement):
        nonlocal occupied
        sql = str(statement.compile(dialect=postgresql.dialect()))
        if "<=>" in sql:
            if overloaded_stage == "rerank":
                occupied = slots.acquire(blocking=False)
                assert occupied
            return [rows[1], rows[3]]
        if "FILTER (WHERE" in sql:
            return [(0, 0)]
        return [rows[2], rows[3]]

    monkeypatch.setattr(rag, "_read_candidates", read_candidates)
    reranker = Mock()
    embedder = FakeEmbedder()
    with tracing.trace_context():
        trace = tracing.start_trace("tutor")
        try:
            hits = rag.retrieve(
                "phân số",
                courseid=1,
                scope="whole_course",
                finished_question_ids=[],
                top_k=2,
                engine=Mock(),
                embedder=embedder,
                reranker=reranker,
            )
        finally:
            if occupied:
                slots.release()
    reranker.score.assert_not_called()
    assert embedder.call_count == 1
    assert [(hit.chunk_id, hit.score) for hit in hits] == [(3, 0.0), (1, 0.0)]
    (rerank_span,) = [step for step in trace.spans if step.name == "rag.rerank"]
    assert rerank_span.status == "skipped"
    assert rerank_span.attrs["n_out"] == 0


def test_reranker_failure_releases_model_slot(monkeypatch):
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(rag, "model_slots", slots)
    reranker = Mock()
    reranker.score.side_effect = RuntimeError("scoring failed")
    rows = {1: SimpleNamespace(content_md="Phân số")}
    with pytest.raises(RuntimeError, match="scoring failed"):
        rag._rerank("phân số", [1], rows, reranker, 1)
    assert slots.acquire(blocking=False)
    slots.release()


def test_embedding_waits_for_an_active_rerank(monkeypatch):
    rerank_started, release_rerank, second_fts = Event(), Event(), Event()
    monkeypatch.setattr(rag, "model_slots", BoundedSemaphore(1))
    row = SimpleNamespace(
        id=1,
        lesson_id="lesson",
        source_type="theory",
        content_md="Phân số",
        answer_bearing=False,
        chunk_metadata={},
    )

    def candidates(engine, statement):
        if statement.compile().params.get("fts_exact") == "câu thứ hai":
            second_fts.set()
        return [row]

    def score(query, passages):
        rerank_started.set()
        assert release_rerank.wait(timeout=2)
        return [1.0]

    monkeypatch.setattr(rag, "_read_candidates", candidates)
    first = FakeEmbedder()
    second = FakeEmbedder()
    reranker = Mock(score=Mock(side_effect=score))
    params = {
        "courseid": 1,
        "scope": "whole_course",
        "finished_question_ids": [],
        "engine": Mock(),
        "reranker": reranker,
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        first_turn = pool.submit(rag.retrieve, "câu đầu", embedder=first, **params)
        try:
            assert rerank_started.wait(timeout=2)
            second_turn = pool.submit(
                rag.retrieve, "câu thứ hai", embedder=second, **params
            )
            assert second_fts.wait(timeout=2)
            assert second.call_count == 0
        finally:
            release_rerank.set()
        assert first_turn.result(timeout=2)
        assert second_turn.result(timeout=2)
    assert second.call_count == 1


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"scope": "current_lesson"}, "requires current_lesson_id"),
        (
            {"scope": "prior_lessons", "current_lesson_id": "one"},
            "requires current_lesson_id and lesson_order",
        ),
        (
            {
                "scope": "prior_lessons",
                "current_lesson_id": "one",
                "lesson_order": ["other"],
            },
            "must be present",
        ),
        ({"scope": "global"}, "Unknown retrieval scope"),
        ({"scope": "whole_course", "top_k": 0}, "top_k must be positive"),
    ],
)
def test_retrieve_rejects_invalid_inputs_before_embedding(
    params: dict, message: str
) -> None:
    embedder = FakeEmbedder()
    with pytest.raises(ValueError, match=message):
        rag.retrieve(
            "phân số",
            courseid=1,
            finished_question_ids=[],
            embedder=embedder,
            **params,
        )
    assert embedder.call_count == 0


def test_retrieve_skips_reranking_without_candidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read = Mock(return_value=[])
    monkeypatch.setattr(rag, "_read_candidates", read)
    reranker = Mock()
    embedder = FakeEmbedder()
    params = {
        "courseid": 1,
        "scope": "whole_course",
        "finished_question_ids": [],
        "engine": Mock(),
        "embedder": embedder,
        "reranker": reranker,
    }
    assert rag.retrieve(" ", **params) == []
    read.assert_not_called()
    assert embedder.call_count == 0
    assert rag.retrieve("phân số", **params) == []
    reranker.score.assert_not_called()


def test_both_queries_allow_only_approved_finished_answers_and_visible_lessons(
    monkeypatch,
):
    read = Mock(return_value=[])
    monkeypatch.setattr(rag, "_read_candidates", read)
    assert (
        rag.retrieve(
            "phân số",
            courseid=1,
            scope="whole_course",
            finished_question_ids=["question-1"],
            allowed_lesson_ids=["visible"],
            engine=Mock(),
            embedder=FakeEmbedder(),
            reranker=Mock(),
        )
        == []
    )
    assert read.call_count == 2
    for call in read.call_args_list:
        statement = call.args[1].compile(dialect=postgresql.dialect())
        assert "answer_bearing IS false" in str(statement)
        assert "question_id = ANY" in str(statement)
        assert {"solution_approved": True} in statement.params.values()
        assert "lesson_id IN" in str(statement)
        assert statement.params["finished_qids"] == ["question-1"]
        assert ["visible"] in statement.params.values()


@pytest.mark.parametrize("exam_closed", [False, True])
def test_random_exam_draw_uses_moodle_review_allowlist_in_both_queries(
    monkeypatch, exam_closed
):
    # Moodle excludes both identities of the drawn question until its exam closes.
    drawn = ["71", "toan9.C1.L1.Q002"]
    practice = ["72", "toan9.C1.L1.Q003"]
    allowed = practice + (drawn if exam_closed else [])
    read = Mock(return_value=[])
    monkeypatch.setattr(rag, "_read_candidates", read)
    rag.retrieve(
        "phân số",
        courseid=1,
        scope="whole_course",
        finished_question_ids=allowed,
        engine=Mock(),
        embedder=FakeEmbedder(),
        reranker=Mock(),
    )
    assert read.call_count == 2
    for call in read.call_args_list:
        statement = call.args[1].compile(dialect=postgresql.dialect())
        assert "question_id = ANY" in str(statement)
        assert all(qid in statement.params["finished_qids"] for qid in practice)
        assert all(
            (qid in statement.params["finished_qids"]) == exam_closed for qid in drawn
        )
