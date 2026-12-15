import sys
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


def test_retrieve_reranks_only_first_twenty_and_returns_requested_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        SimpleNamespace(
            id=index,
            lesson_id="one",
            source_type="theory",
            content_md=str(index),
            chunk_metadata={"title": "Phân số"},
        )
        for index in range(1, 31)
    ]
    monkeypatch.setattr(rag, "_read_candidates", lambda *_: rows)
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
    reranker.score.assert_called_once_with("phân số", [str(i) for i in range(1, 21)])
    assert [(hit.chunk_id, hit.score, hit.lesson_ref.title) for hit in hits] == [
        (20, 20.0, "Phân số"),
        (19, 19.0, "Phân số"),
    ]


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
