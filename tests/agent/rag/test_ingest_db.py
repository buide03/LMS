"""PostgreSQL integration tests for RAG schema and idempotent ingestion."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from evals.rag import rag_eval
from lms.agent.rag import cli
from lms.agent.rag.embed import EMBEDDING_DIM, FakeEmbedder
from lms.agent.rag.ingest import ingest_lesson_pack, ingest_path
from lms.agent.rag.models import RagChunk
from lms.agent.rag.rerank import FakeReranker
from lms.agent.rag.retrieve import (
    LessonRef,
    _filters,
    _fts_query,
    _read_candidates,
    _vector_query,
    retrieve,
)
from lms.agent.tutor import tools
from lms.content.schemas import (
    KcItem,
    LessonPack,
    LessonPackChapter,
    LessonPackSection,
    SolutionApproval,
    SolutionItem,
    WorkedExample,
)
from lms.core.models import AgentSpan, AgentTrace
from lms.core.tracing import persistence

pytestmark = pytest.mark.db

TEST_COURSE_ID = 90023
TEST_COURSE_DIR_ID = 90024


def test_cli_trace_tracks_new_replaced_and_cached_chunks(
    pg_connection,
    revisions,
    migrate_scratch,
    monkeypatch,
    tmp_path,
):
    migrate_scratch(
        pg_connection,
        *(step.module.upgrade for step in reversed(list(revisions.walk_revisions()))),
    )
    for module in (cli, persistence):
        monkeypatch.setattr(module, "get_session", lambda: Session(pg_connection))
    monkeypatch.setattr(persistence, "export_trace", lambda trace: None)
    pack = tmp_path / "pack.json"
    args = ["ingest", "--course", "7", "--pack", str(pack), "--fake-embedder"]
    runner = CliRunner()
    for lesson_pack in (_build_pack(), _build_pack(sec1_md="Nội dung mới.")):
        pack.write_text(lesson_pack.model_dump_json(), encoding="utf-8")
        result = runner.invoke(cli.app, args)
        assert result.exit_code == 0, (result.output, result.exception)
    assert runner.invoke(cli.app, args).exit_code == 0
    with Session(pg_connection) as db:
        traces = db.scalars(select(AgentTrace).order_by(AgentTrace.started_at)).all()
        assert len(traces) == 3 and all(
            row.agent == "rag_ingest" and row.courseid == 7 and row.status == "ok"
            for row in traces
        )
        spans = db.scalars(select(AgentSpan).order_by(AgentSpan.started_at)).all()
        added, replaced, cached = (step.attrs for step in spans)
        assert all(
            step.name == "rag.ingest" and step.attrs["lessons"] == 1 for step in spans
        )
        assert added["inserted"] > 0 and added["updated"] == 0
        assert (
            replaced["inserted"] == replaced["deleted"] == 0
            and replaced["updated"] == 1
        )
        assert cached["skipped"] == added["inserted"] and cached["embed_ms"] == 0


@pytest.fixture
def clean_db(scratch_engine: Engine, revisions, migrate_scratch) -> Engine:
    with scratch_engine.begin() as conn:
        migrate_scratch(conn, revisions.get_revision("20261208_03").module.upgrade)
    return scratch_engine


def _build_pack(
    *,
    lesson_id: str = "toan7-t1.C2.L5",
    sec1_md: str = "Số thập phân hữu hạn viết được dưới dạng phân số tối giản có mẫu chỉ gồm ước nguyên tố $2$ và $5$.",
    sec2_md: str = "Số thập phân vô hạn tuần hoàn có phần lặp lại mãi mãi gọi là chu kì, ví dụ $0,(3)$.",
    include_sec2: bool = True,
) -> LessonPack:
    sections = [
        LessonPackSection(
            anchor="c2-l5-s1",
            title="1. Số thập phân hữu hạn",
            content_md=sec1_md,
            kc_codes=["G7.C2.L5.K1"],
            page=31,
        )
    ]
    if include_sec2:
        sections.append(
            LessonPackSection(
                anchor="c2-l5-s2",
                title="2. Số thập phân vô hạn tuần hoàn",
                content_md=sec2_md,
                kc_codes=["G7.C2.L5.K2"],
                page=32,
            )
        )
    return LessonPack(
        schema_version="1.0",
        lesson_id=lesson_id,
        book_id="toan7-t1",
        grade=7,
        chapter=LessonPackChapter(no=2, title="Số thực"),
        title="Làm quen với số thập phân vô hạn tuần hoàn",
        cmid=340,
        sections=sections,
        kcs=[
            KcItem(
                code="G7.C2.L5.K1",
                name="Nhận biết số thập phân hữu hạn",
                description="Phân biệt số thập phân hữu hạn và vô hạn tuần hoàn.",
                section_anchors=["c2-l5-s1"],
            )
        ],
        worked_examples=[
            WorkedExample(
                question_id=f"{lesson_id}.EX1",
                stem_md="Viết $\\frac{1}{4}$ và $\\frac{1}{3}$ dưới dạng số thập phân.",
                solution_md="Ta có $\\frac{1}{4} = 0,25$ và $\\frac{1}{3} = 0,(3)$.",
                kc_codes=["G7.C2.L5.K1"],
                anchor="c2-l5-s1",
                difficulty="easy",
            )
        ],
        practice_question_ids=[f"{lesson_id}.Q001", f"{lesson_id}.Q002"],
        approved_by="gv_nguyenvana",
        approved_at=datetime(2026, 12, 20, 9, 0, tzinfo=UTC),
        content_hash="sha256:synthetic",
    )


def _sample_solutions(lesson_id: str = "toan7-t1.C2.L5") -> list[SolutionItem]:
    approval = SolutionApproval(
        answer_source="book_solution", answer_checked=False, cross_check_agree=None
    )
    return [
        SolutionItem(
            approval=approval,
            question_id=f"{lesson_id}.Q001",
            solution_md="Chia tử cho mẫu: $5 : 6 = 0,8(3)$.",
            kc_codes=["G7.C2.L5.K2"],
            quiz_cmids=[345],
        ),
        SolutionItem(
            approval=approval,
            question_id=f"{lesson_id}.Q002",
            solution_md="Mẫu $20 = 2^2 \\cdot 5$ nên $\\frac{3}{20} = 0,15$ là số thập phân hữu hạn.",
            kc_codes=["G7.C2.L5.K1"],
            quiz_cmids=[345],
        ),
    ]


def test_rag_chunk_indexes_and_constraints_exist(
    clean_db: Engine, pg_schema: str
) -> None:
    with Session(clean_db) as session:
        indexes = {
            row[0]: row[1]
            for row in session.execute(
                text(
                    "SELECT indexname, indexdef FROM pg_indexes "
                    "WHERE schemaname = :schema AND tablename = 'rag_chunk'"
                ),
                {"schema": pg_schema},
            ).all()
        }
        constraints = {
            row[0]
            for row in session.execute(
                text(
                    "SELECT conname FROM pg_constraint c "
                    "JOIN pg_class t ON c.conrelid = t.oid "
                    "JOIN pg_namespace n ON t.relnamespace = n.oid "
                    "WHERE n.nspname = :schema AND t.relname = 'rag_chunk'"
                ),
                {"schema": pg_schema},
            ).all()
        }

    assert "ix_rag_chunk_embedding_hnsw" in indexes
    assert "USING hnsw" in indexes["ix_rag_chunk_embedding_hnsw"]
    assert "vector_cosine_ops" in indexes["ix_rag_chunk_embedding_hnsw"]

    assert "ix_rag_chunk_tsv_gin" in indexes
    assert "USING gin" in indexes["ix_rag_chunk_tsv_gin"]

    assert "uq_rag_chunk_course_hash" in constraints


@pytest.mark.parametrize(
    "query",
    [
        "Mình chưa hiểu cách tìm ước chung lớn nhất của hai số…",
        "Minh chua hieu cach tim uoc chung lon nhat cua hai so...",
    ],
)
def test_natural_vietnamese_question_matches_ingested_fts(
    clean_db: Engine, pg_schema: str, query: str
):
    pack = _build_pack(
        sec1_md="Ước chung lớn nhất (ƯCLN) là ước lớn nhất trong các ước chung.",
        sec2_md="Số thập phân tuần hoàn có phần lặp lại.",
    )
    with Session(clean_db) as session, session.begin():
        ingest_lesson_pack(session, FakeEmbedder(), course_id=TEST_COURSE_ID, pack=pack)
        (has_lexeme, old_match) = session.execute(
            text(
                "SELECT tsv @@ to_tsquery('simple', 'uoc & chung'), "
                "tsv @@ websearch_to_tsquery('simple', unaccent(:query)) "
                f"FROM {pg_schema}.rag_chunk WHERE courseid = :courseid "
                "AND source_type = 'theory' AND metadata->>'anchor' = 'c2-l5-s1'"
            ),
            {"query": query, "courseid": TEST_COURSE_ID},
        ).one()
    assert has_lexeme and not old_match
    filters = _filters(
        courseid=TEST_COURSE_ID,
        scope="whole_course",
        source_types=["theory"],
        finished_question_ids=[],
    )
    hits = _read_candidates(clean_db, _fts_query(filters.clauses, query))
    assert hits[0].chunk_metadata["anchor"] == "c2-l5-s1"


def test_ingest_is_idempotent_updates_only_changed_section_and_marks_solutions(
    clean_db: Engine,
    pg_schema: str,
) -> None:
    pack = _build_pack()
    solutions = _sample_solutions()
    embedder = FakeEmbedder()

    # 1. Initial ingest: 2 theory + 1 worked_example + 2 solutions = 5 chunks.
    with Session(clean_db) as session, session.begin():
        first = ingest_lesson_pack(
            session,
            embedder,
            course_id=TEST_COURSE_ID,
            pack=pack,
            solutions=solutions,
        )

    assert first.total_chunks == 5
    assert first.inserted == 5
    assert first.deleted == 0
    assert first.unchanged == 0
    assert embedder.call_count == 1
    assert len(embedder.embedded_texts) == 5

    with Session(clean_db) as session:
        rows = session.scalars(
            select(RagChunk).where(RagChunk.courseid == TEST_COURSE_ID)
        ).all()
        assert len(rows) == 5
        assert all(len(row.embedding) == EMBEDDING_DIM for row in rows)

        solution_rows = [row for row in rows if row.source_type == "solution"]
        assert len(solution_rows) == 2
        assert all(row.answer_bearing is True for row in solution_rows)
        assert {row.question_id for row in solution_rows} == {
            "toan7-t1.C2.L5.Q001",
            "toan7-t1.C2.L5.Q002",
        }
        non_solution_rows = [row for row in rows if row.source_type != "solution"]
        assert all(row.answer_bearing is False for row in non_solution_rows)

        # Verify FTS (unaccent + simple) and pgvector cosine distance query both work.
        fts_hits = session.execute(
            text(
                f"SELECT id FROM {pg_schema}.rag_chunk "
                "WHERE courseid = :cid "
                "AND tsv @@ to_tsquery('simple', unaccent('thap & phan'))"
            ),
            {"cid": TEST_COURSE_ID},
        ).all()
        assert len(fts_hits) >= 2

        query_vec = (
            "[" + ",".join(str(x) for x in FakeEmbedder().embed(["chu kì"])[0]) + "]"
        )
        vec_hits = session.execute(
            text(
                "SELECT id, (embedding <=> CAST(:qvec AS vector(1024))) AS dist "
                f"FROM {pg_schema}.rag_chunk WHERE courseid = :cid ORDER BY dist ASC LIMIT 3"
            ),
            {"cid": TEST_COURSE_ID, "qvec": query_vec},
        ).all()
        assert len(vec_hits) == 3

    # 2. Re-run unchanged: 0 embedder calls, 0 inserts, 0 deletes.
    embedder.call_count = 0
    embedder.embedded_texts.clear()
    with Session(clean_db) as session, session.begin():
        second = ingest_lesson_pack(
            session,
            embedder,
            course_id=TEST_COURSE_ID,
            pack=pack,
            solutions=solutions,
        )

    assert second.total_chunks == 5
    assert second.inserted == 0
    assert second.deleted == 0
    assert second.unchanged == 5
    assert embedder.call_count == 0
    assert embedder.embedded_texts == []

    # 3. Edit 1 section only: only that 1 section is embedded and replaced.
    edited_pack = _build_pack(
        sec2_md="Mục 2 cập nhật: Ví dụ $0,1(6)$ có chu kì là $6$."
    )
    embedder.call_count = 0
    embedder.embedded_texts.clear()
    with Session(clean_db) as session, session.begin():
        third = ingest_lesson_pack(
            session,
            embedder,
            course_id=TEST_COURSE_ID,
            pack=edited_pack,
            solutions=solutions,
        )

    assert third.total_chunks == 5
    assert third.inserted == 1
    assert third.deleted == 1
    assert third.unchanged == 4
    assert embedder.call_count == 1
    assert len(embedder.embedded_texts) == 1
    assert "Mục 2 cập nhật" in embedder.embedded_texts[0]

    # 4. Removing section 2 also invalidates Q001's inferred section metadata.
    shrunk_pack = _build_pack(include_sec2=False)
    embedder.call_count = 0
    embedder.embedded_texts.clear()
    with Session(clean_db) as session, session.begin():
        fourth = ingest_lesson_pack(
            session,
            embedder,
            course_id=TEST_COURSE_ID,
            pack=shrunk_pack,
            solutions=solutions,
        )
    with Session(clean_db) as session:
        remaining = session.scalars(
            select(RagChunk).where(RagChunk.courseid == TEST_COURSE_ID)
        ).all()

    assert fourth.total_chunks == 4
    assert fourth.inserted == 1
    assert fourth.deleted == 2
    assert fourth.unchanged == 3
    assert embedder.call_count == 1
    assert embedder.embedded_texts == [solutions[0].solution_md]

    old_solution = next(
        row for row in solution_rows if row.question_id == solutions[0].question_id
    )
    new_solution = next(
        row for row in remaining if row.question_id == old_solution.question_id
    )
    assert old_solution.meta["anchor"] == "c2-l5-s2"
    assert old_solution.meta["section_title"] == pack.sections[1].title
    assert new_solution.meta == {
        **old_solution.meta,
        "anchor": None,
        "section_title": None,
    }
    assert new_solution.content_hash != old_solution.content_hash
    assert new_solution.answer_bearing is True
    assert {row.id for row in remaining if row.id != new_solution.id} == {
        row.id for row in rows if row.meta["anchor"] != "c2-l5-s2"
    }


def test_ingest_directory_prunes_removed_pack_without_reembedding_other_pack(
    clean_db: Engine, tmp_path: Path
) -> None:
    pack_1 = _build_pack(lesson_id="toan7-t1.C2.L5")
    pack_2 = _build_pack(
        lesson_id="toan7-t1.C2.L6",
        sec1_md="Số vô tỉ là số viết được dưới dạng số thập phân vô hạn không tuần hoàn.",
        include_sec2=False,
    )
    solutions = [
        SolutionItem(
            question_id="toan7-t1.C2.L5.Q001",
            solution_md="Lời giải câu Q001.",
            kc_codes=["G7.C2.L5.K2"],
            quiz_cmids=[345],
            approval=SolutionApproval(
                answer_source="book_solution",
                answer_checked=False,
                cross_check_agree=None,
            ),
        )
    ]

    p1_path = tmp_path / "toan7-t1.C2.L5.json"
    p2_path = tmp_path / "toan7-t1.C2.L6.json"
    sol_path = tmp_path / "solutions.json"
    p1_path.write_text(pack_1.model_dump_json(indent=2), encoding="utf-8")
    p2_path.write_text(pack_2.model_dump_json(indent=2), encoding="utf-8")
    sol_path.write_text(
        json.dumps([s.model_dump() for s in solutions], ensure_ascii=False),
        encoding="utf-8",
    )

    embedder = FakeEmbedder()
    with Session(clean_db) as session, session.begin():
        res_initial = ingest_path(
            session,
            embedder,
            course_id=TEST_COURSE_DIR_ID,
            pack_path=tmp_path,
        )
    # pack_1 (2 theory + 1 example + 1 solution = 4) + pack_2 (1 theory + 1 example = 2) = 6
    assert res_initial.total_chunks == 6
    assert res_initial.inserted == 6

    # Remove pack_2 from directory and re-ingest: pack_2's 2 chunks deleted, 0 embeddings.
    p2_path.unlink()
    embedder.call_count = 0
    embedder.embedded_texts.clear()
    with Session(clean_db) as session, session.begin():
        res_pruned = ingest_path(
            session,
            embedder,
            course_id=TEST_COURSE_DIR_ID,
            pack_path=tmp_path,
        )

    assert res_pruned.total_chunks == 4
    assert res_pruned.deleted == 2
    assert res_pruned.unchanged == 4
    assert embedder.call_count == 0


@pytest.fixture
def retrieval_corpus(clean_db: Engine) -> Engine:
    with Session(clean_db) as session, session.begin():
        embedder = FakeEmbedder()
        for lesson_id in ("z-before", "m-current", "a-after"):
            ingest_lesson_pack(
                session,
                embedder,
                course_id=TEST_COURSE_ID,
                pack=_build_pack(lesson_id=lesson_id),
                solutions=_sample_solutions(lesson_id)
                if lesson_id == "m-current"
                else [],
            )
        ingest_lesson_pack(
            session,
            embedder,
            course_id=TEST_COURSE_DIR_ID,
            pack=_build_pack(lesson_id="other-course"),
            solutions=_sample_solutions("other-course"),
        )
    return clean_db


@pytest.mark.parametrize(
    ("scope", "expected_lessons"),
    [
        ("current_lesson", {"m-current"}),
        ("prior_lessons", {"z-before", "m-current"}),
        ("whole_course", {"z-before", "m-current", "a-after"}),
    ],
)
def test_retrieve_filters_course_and_scope_in_both_branches(
    retrieval_corpus: Engine, scope: str, expected_lessons: set[str]
) -> None:
    query = "số thập phân"
    embedder = FakeEmbedder()
    params = {
        "courseid": TEST_COURSE_ID,
        "current_lesson_id": "m-current",
        "lesson_order": ["z-before", "m-current", "a-after"],
        "scope": scope,
        "finished_question_ids": [],
    }
    filters = _filters(**params).clauses
    eligible = {
        (lesson_id, source_type, anchor)
        for lesson_id in expected_lessons
        for source_type, anchor in (
            ("theory", "c2-l5-s1"),
            ("theory", "c2-l5-s2"),
            ("worked_example", "c2-l5-s1"),
        )
    }
    for statement in (
        _vector_query(filters, embedder.embed([query])[0]),
        _fts_query(filters, query),
    ):
        assert {
            (hit.lesson_id, hit.source_type, hit.chunk_metadata["anchor"])
            for hit in _read_candidates(retrieval_corpus, statement)
        } == eligible

    hits = retrieve(
        query,
        **params,
        engine=retrieval_corpus,
        embedder=embedder,
        reranker=FakeReranker(),
    )
    visible = {(hit.lesson_id, hit.source_type, hit.lesson_ref.anchor) for hit in hits}
    assert len(hits) == len(visible) == min(5, len(eligible))
    assert visible <= eligible


def test_retrieve_applies_source_and_kc_filters_and_builds_section_ref(
    retrieval_corpus: Engine,
) -> None:
    params = {
        "courseid": TEST_COURSE_ID,
        "scope": "current_lesson",
        "current_lesson_id": "m-current",
        "source_types": ["theory", "transcript"],
        "kc_codes": ["unknown", "G7.C2.L5.K1"],
        "finished_question_ids": ["m-current.Q001"],
    }
    query = "so thap phan"
    embedder = FakeEmbedder()
    filters = _filters(**params).clauses
    for statement in (
        _vector_query(filters, embedder.embed([query])[0]),
        _fts_query(filters, query),
    ):
        (candidate,) = _read_candidates(retrieval_corpus, statement)
        assert candidate.id > 0

    (hit,) = retrieve(
        query,
        **params,
        engine=retrieval_corpus,
        embedder=embedder,
        reranker=FakeReranker(),
    )
    assert hit.source_type == "theory"
    assert hit.lesson_ref == LessonRef(
        "section", 340, "c2-l5-s1", "1. Số thập phân hữu hạn"
    )
    assert hit.chunk_id == candidate.id


def test_retrieve_shows_exact_solution_only_after_submission_in_both_branches(
    retrieval_corpus: Engine,
) -> None:
    blocked, other = _sample_solutions("m-current")
    query = blocked.solution_md
    embedder = FakeEmbedder()
    (query_vector,) = embedder.embed([query])
    params = {
        "courseid": TEST_COURSE_ID,
        "scope": "whole_course",
        "source_types": ["solution"],
    }

    unattempted = _filters(**params, finished_question_ids=[]).clauses
    submitted = _filters(**params, finished_question_ids=[blocked.question_id]).clauses
    submitted_other = _filters(
        **params, finished_question_ids=[other.question_id]
    ).clauses
    for build_statement in (_vector_query, _fts_query):
        request = query_vector if build_statement is _vector_query else query
        assert (
            _read_candidates(retrieval_corpus, build_statement(unattempted, request))
            == []
        )
        (hit,) = _read_candidates(retrieval_corpus, build_statement(submitted, request))
        assert hit.content_md == query
        other_hits = _read_candidates(
            retrieval_corpus, build_statement(submitted_other, request)
        )
        assert query not in {hit.content_md for hit in other_hits}
        if build_statement is _vector_query:
            assert [hit.content_md for hit in other_hits] == [other.solution_md]

    (hit,) = retrieve(
        query,
        **params,
        finished_question_ids=[blocked.question_id],
        engine=retrieval_corpus,
        embedder=embedder,
        reranker=FakeReranker(),
    )
    assert hit.content_md == query
    assert hit.lesson_ref == LessonRef(
        "section", None, "c2-l5-s2", "2. Số thập phân vô hạn tuần hoàn"
    )

    # A worked example stays visible with an empty submission allow-list.
    (example,) = retrieve(
        query,
        courseid=TEST_COURSE_ID,
        scope="current_lesson",
        current_lesson_id="m-current",
        source_types=["worked_example"],
        finished_question_ids=[],
        engine=retrieval_corpus,
        embedder=embedder,
        reranker=FakeReranker(),
    )
    assert example.source_type == "worked_example"


def test_practice_candidates_apply_metadata_scope_and_source_filters(
    retrieval_corpus: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tools, "get_session", lambda: Session(retrieval_corpus))
    with Session(retrieval_corpus) as session, session.begin():
        example = session.scalar(
            select(RagChunk).where(RagChunk.question_id == "m-current.EX1")
        )
        assert example is not None
        # Give each rejected row otherwise eligible metadata.
        for question_id, source_type, answer_bearing, kc_codes, difficulty in [
            ("a-theory", "theory", False, ["G7.C2.L5.K1"], "easy"),
            ("a-solution", "solution", False, ["G7.C2.L5.K1"], "easy"),
            ("a-answer", "worked_example", True, ["G7.C2.L5.K1"], "easy"),
            ("a-other-kc", "worked_example", False, ["G7.C2.L5.K10"], "easy"),
            ("a-too-hard", "worked_example", False, ["G7.C2.L5.K1"], "hard"),
            ("a-no-level", "worked_example", False, ["G7.C2.L5.K1"], None),
            ("a-eligible", "worked_example", False, ["G7.C2.L5.K1"], "medium"),
        ]:
            session.add(
                RagChunk(
                    courseid=TEST_COURSE_ID,
                    lesson_id="m-current",
                    question_id=question_id,
                    source_type=source_type,
                    answer_bearing=answer_bearing,
                    content_md=example.content_md,
                    content_hash=question_id,
                    embedding=example.embedding,
                    tsv=example.tsv,
                    meta={
                        **example.meta,
                        "kc_codes": kc_codes,
                        "difficulty": difficulty,
                    },
                )
            )

    candidates = tools.load_practice_candidates(
        TEST_COURSE_ID,
        ["z-before", "m-current", "other-course"],
        "G7.C2.L5.K1",
        ("easy", "medium"),
        {"m-current.EX1"},
    )
    assert [chunk.question_id for chunk in candidates] == ["a-eligible", "z-before.EX1"]


def test_synthetic_rag_eval_reports_metrics_and_cleans_up_course(
    clean_db: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rag_eval, "get_engine", lambda: clean_db)
    report = rag_eval.run_rag_eval(tmp_path)
    assert report is not None
    assert report.query_count >= 20
    assert report.attempt_count >= 1
    assert report.answer_leaks == 0
    assert report.hybrid.recall_at_5 >= 0.85
    (artifact,) = tmp_path.glob("rag-*.json")
    results = json.loads(artifact.read_text(encoding="utf-8"))
    for name in ("fts", "hybrid"):
        assert 0 <= results[name]["recall_at_5"] <= 1
        assert 0 <= results[name]["mrr"] <= 1
    assert "FakeEmbedder" in results["limitation"]
    courseid = int(artifact.stem.rsplit("-", 1)[-1])
    with clean_db.connect() as connection:
        assert (
            connection.scalar(select(RagChunk.id).where(RagChunk.courseid == courseid))
            is None
        )
