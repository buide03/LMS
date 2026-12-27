"""Idempotent ingestion pipeline from LessonPack + solutions.json to Postgres."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from lms.agent.rag.chunking import ChunkSpec, chunk_lesson_pack, chunk_solution
from lms.agent.rag.embed import Embedder
from lms.agent.rag.models import RagChunk
from lms.content.schemas import LessonPack, SolutionItem
from lms.core.tracing import Span, current_span, elapsed_ms

_SOLUTIONS_ADAPTER = TypeAdapter(list[SolutionItem])


class IngestError(Exception):
    """Raised when lesson pack or solution inputs cannot be loaded or ingested."""


@dataclass(frozen=True, slots=True)
class IngestResult:
    """Summary counters for a single ingest run."""

    course_id: int
    total_chunks: int
    inserted: int
    deleted: int
    unchanged: int
    embed_calls: int


def load_lesson_pack(path: Path) -> LessonPack:
    """Read and validate a LessonPack JSON file."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise IngestError(f"Không thể đọc lesson pack {path}: {exc}") from exc
    try:
        return LessonPack.model_validate_json(raw)
    except ValidationError as exc:
        raise IngestError(f"Lesson pack không hợp lệ ({path}): {exc}") from exc


def load_solutions(path: Path) -> list[SolutionItem]:
    """Read and validate a solutions.json file."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise IngestError(f"Không thể đọc tệp lời giải {path}: {exc}") from exc
    try:
        return _SOLUTIONS_ADAPTER.validate_json(raw)
    except ValidationError as exc:
        raise IngestError(f"Tệp lời giải không hợp lệ ({path}): {exc}") from exc


def _ingest_span() -> Span | None:
    step = current_span()
    return step if step and step.name == "rag.ingest" else None


def _chunk_location(
    lesson_id: str, source_type: str, question_id: str | None, meta: dict
) -> tuple:
    if question_id is not None:
        return lesson_id, source_type, question_id
    return lesson_id, source_type, meta.get("anchor"), meta.get("chunk_index")


def ingest_chunks(
    session: Session,
    embedder: Embedder,
    *,
    course_id: int,
    chunks: Sequence[ChunkSpec],
    scope_lesson_id: str | None = None,
    prune: bool = True,
) -> IngestResult:
    """Sync chunk specs into aitutor.rag_chunk without re-embedding unchanged hashes.

    Flushes changes to ``session``; the caller owns the transaction boundary.
    """
    if course_id <= 0:
        raise IngestError("course_id phải là số nguyên dương.")

    unique_chunks: dict[str, ChunkSpec] = {}
    for chunk in chunks:
        if chunk.content_hash not in unique_chunks:
            unique_chunks[chunk.content_hash] = chunk

    existing_stmt = select(RagChunk.content_hash).where(RagChunk.courseid == course_id)
    if scope_lesson_id is not None:
        existing_stmt = existing_stmt.where(RagChunk.lesson_id == scope_lesson_id)
    existing_hashes = set(session.scalars(existing_stmt).all())

    desired_hashes = set(unique_chunks.keys())
    to_delete = existing_hashes - desired_hashes if prune else set()
    to_insert = [
        chunk
        for content_hash, chunk in unique_chunks.items()
        if content_hash not in existing_hashes
    ]
    unchanged = len(unique_chunks) - len(to_insert)

    step = _ingest_span()
    deleted = updated = 0
    if to_delete:
        del_stmt = delete(RagChunk).where(
            RagChunk.courseid == course_id,
            RagChunk.content_hash.in_(to_delete),
        )
        if scope_lesson_id is not None:
            del_stmt = del_stmt.where(RagChunk.lesson_id == scope_lesson_id)
        if step:
            # Replacement is reported by location while storage remains hash-based.
            removed = session.execute(
                del_stmt.returning(
                    RagChunk.lesson_id,
                    RagChunk.source_type,
                    RagChunk.question_id,
                    RagChunk.meta,
                )
            ).all()
            deleted = len(removed)
            old_locations = Counter(_chunk_location(*row) for row in removed)
            new_locations = Counter(
                _chunk_location(
                    chunk.lesson_id,
                    chunk.source_type,
                    chunk.question_id,
                    chunk.metadata,
                )
                for chunk in to_insert
            )
            updated = sum((old_locations & new_locations).values())
        else:
            del_result = session.execute(del_stmt)
            deleted = int(del_result.rowcount or 0)

    embed_calls = 0
    if to_insert:
        started = monotonic()
        try:
            vectors = embedder.embed([chunk.content_md for chunk in to_insert])
        finally:
            if step:
                step.set(embed_ms=elapsed_ms(started))
        embed_calls = 1
        if len(vectors) != len(to_insert):
            raise IngestError(
                f"Embedder trả về {len(vectors)} vector cho {len(to_insert)} chunk."
            )
        for chunk, vector in zip(to_insert, vectors, strict=True):
            session.add(
                RagChunk(
                    courseid=course_id,
                    lesson_id=chunk.lesson_id,
                    source_type=chunk.source_type,
                    content_md=chunk.content_md,
                    meta=chunk.metadata,
                    answer_bearing=chunk.answer_bearing,
                    question_id=chunk.question_id,
                    embedding=vector,
                    tsv=func.to_tsvector("simple", func.unaccent(chunk.content_md)),
                    content_hash=chunk.content_hash,
                )
            )

    session.flush()
    if step:
        step.set(
            inserted=len(to_insert) - updated,
            updated=updated,
            deleted=deleted - updated,
            skipped=unchanged,
        )
    return IngestResult(
        course_id=course_id,
        total_chunks=len(unique_chunks),
        inserted=len(to_insert),
        deleted=deleted,
        unchanged=unchanged,
        embed_calls=embed_calls,
    )


def ingest_lesson_pack(
    session: Session,
    embedder: Embedder,
    *,
    course_id: int,
    pack: LessonPack,
    solutions: Sequence[SolutionItem] = (),
    prune: bool = True,
) -> IngestResult:
    """Chunk and ingest a single LessonPack and its exercise solutions."""
    chunks = chunk_lesson_pack(pack, course_id=course_id, solutions=solutions)
    return ingest_chunks(
        session,
        embedder,
        course_id=course_id,
        chunks=chunks,
        scope_lesson_id=pack.lesson_id,
        prune=prune,
    )


def _discover_pack_files(directory: Path) -> list[Path]:
    direct = [
        path
        for path in sorted(directory.glob("*.json"))
        if path.name != "solutions.json"
    ]
    if direct:
        return direct
    nested_dir = directory / "lesson_packs"
    if nested_dir.is_dir():
        nested = [
            path
            for path in sorted(nested_dir.glob("*.json"))
            if path.name != "solutions.json"
        ]
        if nested:
            return nested
    raise IngestError(f"Không tìm thấy tệp lesson pack JSON nào trong {directory}")


def _resolve_solutions_for_dir(
    pack_dir: Path, solutions_path: Path | None
) -> list[SolutionItem]:
    if solutions_path is not None:
        return load_solutions(solutions_path)
    candidates = [pack_dir / "solutions.json"]
    if pack_dir.name == "lesson_packs":
        candidates.append(pack_dir.parent / "solutions.json")
    for candidate in candidates:
        if candidate.is_file():
            return load_solutions(candidate)
    return []


def _resolve_solutions_for_file(
    pack_file: Path, pack: LessonPack, solutions_path: Path | None
) -> list[SolutionItem]:
    if solutions_path is not None:
        all_solutions = load_solutions(solutions_path)
        explicit = True
    else:
        candidates = [pack_file.parent / "solutions.json"]
        if pack_file.parent.name == "lesson_packs":
            candidates.append(pack_file.parent.parent / "solutions.json")
        all_solutions = []
        explicit = False
        for candidate in candidates:
            if candidate.is_file():
                all_solutions = load_solutions(candidate)
                break

    if not all_solutions:
        return []

    other_packs = [
        p
        for p in pack_file.parent.glob("*.json")
        if p.name != "solutions.json" and p.resolve() != pack_file.resolve()
    ]
    practice_ids = set(pack.practice_question_ids)
    matched: list[SolutionItem] = []
    for sol in all_solutions:
        if sol.lesson_id is not None:
            if sol.lesson_id == pack.lesson_id:
                matched.append(sol)
        elif practice_ids:
            if sol.question_id in practice_ids:
                matched.append(sol)
        elif (
            sol.question_id.startswith(f"{pack.lesson_id}.")
            or explicit
            or not other_packs
        ):
            matched.append(sol)
    return matched


def ingest_path(
    session: Session,
    embedder: Embedder,
    *,
    course_id: int,
    pack_path: Path,
    solutions_path: Path | None = None,
) -> IngestResult:
    """Ingest either a single LessonPack file or a directory of LessonPack files."""
    if not pack_path.exists():
        raise IngestError(f"Không tìm thấy đường dẫn lesson pack: {pack_path}")

    if pack_path.is_file():
        pack = load_lesson_pack(pack_path)
        if step := _ingest_span():
            step.set(lessons=1)
        solutions = _resolve_solutions_for_file(pack_path, pack, solutions_path)
        return ingest_lesson_pack(
            session,
            embedder,
            course_id=course_id,
            pack=pack,
            solutions=solutions,
            prune=True,
        )

    if pack_path.is_dir():
        pack_files = _discover_pack_files(pack_path)
        packs = [load_lesson_pack(file_path) for file_path in pack_files]
        if step := _ingest_span():
            step.set(lessons=len(packs))
        solutions = _resolve_solutions_for_dir(pack_path, solutions_path)

        question_to_lesson: dict[str, str] = {}
        for pack in packs:
            for qid in pack.practice_question_ids:
                question_to_lesson[qid] = pack.lesson_id

        solutions_by_lesson: dict[str, list[SolutionItem]] = {
            pack.lesson_id: [] for pack in packs
        }
        orphan_solutions: list[SolutionItem] = []

        for sol in solutions:
            target_lesson = sol.lesson_id or question_to_lesson.get(sol.question_id)
            if target_lesson is None:
                for pack in packs:
                    if sol.question_id.startswith(f"{pack.lesson_id}."):
                        target_lesson = pack.lesson_id
                        break
            if target_lesson is None and len(packs) == 1:
                target_lesson = packs[0].lesson_id

            if target_lesson is not None and target_lesson in solutions_by_lesson:
                solutions_by_lesson[target_lesson].append(sol)
            else:
                orphan_solutions.append(sol)

        all_chunks: list[ChunkSpec] = []
        for pack in packs:
            all_chunks.extend(
                chunk_lesson_pack(
                    pack,
                    course_id=course_id,
                    solutions=solutions_by_lesson[pack.lesson_id],
                )
            )
        for sol in orphan_solutions:
            chunk = chunk_solution(
                sol, course_id=course_id, lesson_id=sol.lesson_id or ""
            )
            if chunk is not None:
                all_chunks.append(chunk)

        return ingest_chunks(
            session,
            embedder,
            course_id=course_id,
            chunks=all_chunks,
            scope_lesson_id=None,
            prune=True,
        )

    raise IngestError(f"Đường dẫn lesson pack không hợp lệ: {pack_path}")
