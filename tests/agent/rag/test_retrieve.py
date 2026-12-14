from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql

from lms.agent.rag import retrieve as rag
from lms.agent.rag.embed import FakeEmbedder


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
