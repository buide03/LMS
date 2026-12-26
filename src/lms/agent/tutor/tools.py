"""Validate and dispatch Tutor tools in the authenticated course scope."""

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Annotated, Any, Literal
from xml.sax.saxutils import escape

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    ValidationError,
    field_validator,
)
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import load_only
from starlette.concurrency import run_in_threadpool

from lms.agent.guards.input_guard import redact_pii
from lms.agent.memory.mastery import read_mastery
from lms.agent.memory.models import StudentMemory
from lms.agent.memory.validator import (
    MemoryInput,
    MemoryRejected,
    MemoryType,
    indexed_course_codes,
    redact_memory_pii,
    resolve_memory,
    save_memory,
    unexpired,
    validate_codes,
)
from lms.agent.rag.models import RagChunk
from lms.agent.rag.retrieve import RetrievedChunk, Scope, retrieve
from lms.agent.tutor.audit import TurnAudit
from lms.agent.tutor.context_builder import (
    LessonRef,
    TurnContext,
    get_pack,
    lesson_section_refs,
)
from lms.agent.tutor.escalation import SubmitEscalation, escalate
from lms.agent.tutor.moodle_client import (
    EscalationReason,
    EscalationUrgency,
    LessonContext,
    MoodleClient,
    MoodleError,
)
from lms.agent.tutor.trace_payload import redact_payload_text
from lms.content.schemas import KcItem, LessonPack, LessonPackSection
from lms.core.db import get_session
from lms.core.llm import ToolCallPart, ToolResultPart, ToolSpec
from lms.core.tracing import span

Source = Literal["theory", "worked_example", "solution", "transcript"]
logger = logging.getLogger(__name__)
_PRACTICE_DIFFICULTIES = {
    "easier": ("easy", "medium"),
    "same": ("medium", "easy", "hard"),
    "harder": ("hard", "medium"),
}


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Search(ToolInput):
    query: Annotated[
        str,
        Field(
            min_length=1,
            max_length=2000,
            description="Truy vấn tiếng Việt, cụ thể, có thuật ngữ Toán.",
        ),
    ]
    scope: Annotated[
        Scope,
        Field(
            description="prior_lessons gồm bài hiện tại và các bài đứng trước theo thứ tự trong khoá."
        ),
    ]
    source_types: Annotated[
        list[Source], Field(description="Liệt kê các loại nguồn được phép trả về.")
    ]
    kc_codes: Annotated[
        list[str] | None, Field(description="Lọc theo KC nếu biết; null nếu không.")
    ]
    top_k: Annotated[int, Field(ge=1, le=8, description="1–8, mặc định 5.")]


class GetSection(ToolInput):
    cmid: PositiveInt
    anchor: str = Field(min_length=1, max_length=100)


class FindRefs(ToolInput):
    kc_code: str = Field(
        min_length=1, max_length=100, description="Mã KC, ví dụ G7.C2.L5.K1."
    )


class GetAttempt(ToolInput):
    attempt_id: PositiveInt
    slot: Annotated[
        PositiveInt, Field(description="Số thứ tự câu trong lượt làm (bắt đầu từ 1).")
    ]


class GetPracticeProblem(ToolInput):
    kc_code: str
    difficulty: Literal["easier", "same", "harder"]
    exclude_question_ids: list[str]


class GetMastery(ToolInput):
    kc_codes: list[str]


class RecallMemory(ToolInput):
    types: list[MemoryType]
    kc_codes: list[str] | None
    include_resolved: bool
    limit: int = Field(ge=1, le=10, description="1–10.")


class ResolveMemory(ToolInput):
    memory_id: PositiveInt
    evidence: str


class EscalateToTeacher(ToolInput):
    reason: EscalationReason
    urgency: EscalationUrgency
    summary: str = Field(
        min_length=1, max_length=500, description="Tóm tắt khách quan ≤ 500 ký tự."
    )

    @field_validator("summary")
    @classmethod
    def validate_summary(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("The summary must not contain null characters")
        return value


_MEMORY_MODELS = {
    "get_student_mastery": (
        GetMastery,
        "Lấy mức thành thạo (0–1), số lần luyện và xu hướng 7 ngày của học sinh hiện tại theo KC.",
    ),
    "recall_student_memory": (
        RecallMemory,
        "Đọc thêm ghi nhớ dài hạn về học sinh hiện tại ngoài phần đã có trong <student_profile>.",
    ),
    "save_student_memory": (
        MemoryInput,
        "Lưu một ghi nhớ dài hạn có bằng chứng rõ: hiểu lầm lặp lại, sở thích cách học, hoặc mục tiêu học sinh tự nêu. Không lưu thông tin cá nhân, điểm số, cảm xúc nhất thời.",
    ),
    "resolve_misconception": (
        ResolveMemory,
        "Đánh dấu một hiểu lầm đã được khắc phục khi học sinh làm đúng lại phần đó.",
    ),
}


_TOOL_MODELS = {
    "search_course_knowledge": (
        Search,
        "Tìm kiến thức trong tài liệu khoá học (lý thuyết, ví dụ mẫu, lời giải; transcript khi có video). Dùng khi cần kiến thức ngoài mục đang đọc hoặc kiến thức nền bài trước. Trả về tối đa top_k đoạn kèm lesson_ref và chunk_id. Lời giải bài tập chỉ có cho câu học sinh đã nộp và hiện không làm lại.",
    ),
    "get_lesson_section": (
        GetSection,
        "Lấy nội dung một mục bài học (Markdown + LaTeX) theo cmid của Book và anchor của mục.",
    ),
    "find_lesson_refs_for_kc": (
        FindRefs,
        "Trả về danh sách lesson_ref (mục bài đọc, và đoạn video nếu có) giảng một KC, để gắn link khi giảng lại.",
    ),
    "get_attempt_detail": (
        GetAttempt,
        "Lấy đề, câu trả lời của học sinh, số lần thử, KC và trạng thái của một câu trong lượt làm bài. Đáp án đúng và lời giải CHỈ được trả về khi attempt_state=finished.",
    ),
    "get_practice_problem": (
        GetPracticeProblem,
        "Lấy một ví dụ mẫu cùng KC từ tài liệu khoá học, kèm lời giải để hướng dẫn ở bậc 4 của thang gợi ý. Loại các mã câu đã dùng trong phiên.",
    ),
    **_MEMORY_MODELS,
    "escalate_to_teacher": (
        EscalateToTeacher,
        "Báo ngay cho giáo viên phụ trách: dấu hiệu tâm lý/an toàn, bế tắc sau đủ 4 bậc gợi ý, hoặc phát hiện nội dung bài học có lỗi.",
    ),
}


def _strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema()
    del schema["title"]
    for field in schema["properties"].values():
        for key in (
            "title",
            "minimum",
            "maximum",
            "exclusiveMinimum",
            "minLength",
            "maxLength",
        ):
            field.pop(key, None)
        if "anyOf" in field:
            value, null = field.pop("anyOf")
            field.update(value)
            field["type"] = [value["type"], null["type"]]
    return schema


TOOL_SPECS = tuple(
    ToolSpec(name, description, _strict_schema(model))
    for name, (model, description) in _TOOL_MODELS.items()
)

_ERROR_TEXT = {
    "no_practice_problem": "Chưa tìm thấy ví dụ mẫu phù hợp để luyện tập.",
    "INVALID_ARGUMENT": "Tham số tra cứu không hợp lệ.",
    "FORBIDDEN_SCOPE": "Dữ liệu nằm ngoài phạm vi của phiên học này.",
    "NOT_FOUND": "Không tìm thấy nội dung cần tra cứu.",
    "TIMEOUT": "Tra cứu mất quá nhiều thời gian.",
    "INTERNAL": "Tạm thời không thể tra cứu nội dung.",
    "ANSWER_HIDDEN_ATTEMPT_IN_PROGRESS": "Đáp án được ẩn khi lượt làm bài chưa kết thúc.",
}


def load_practice_candidates(
    courseid: int,
    lesson_ids: list[str],
    kc_code: str,
    difficulties: tuple[str, ...],
    exclude_question_ids: set[str],
) -> list[RagChunk]:
    """Load eligible worked examples in stable question ID order."""
    statement = (
        select(RagChunk)
        .options(
            load_only(
                RagChunk.lesson_id,
                RagChunk.question_id,
                RagChunk.content_md,
                RagChunk.meta,
            )
        )
        .where(
            RagChunk.courseid == courseid,
            RagChunk.lesson_id.in_(lesson_ids),
            RagChunk.source_type == "worked_example",
            RagChunk.answer_bearing.is_(False),
            RagChunk.question_id != "",
            RagChunk.question_id.not_in(exclude_question_ids),
            RagChunk.meta.contains({"kc_codes": [kc_code]}),
            RagChunk.meta["difficulty"].astext.in_(difficulties),
        )
        .order_by(RagChunk.question_id, RagChunk.id)
    )
    with get_session() as db:
        return list(db.scalars(statement))


class TutorTools:
    def __init__(
        self,
        moodle: MoodleClient,
        directory: Path,
        context: TurnContext,
        audit: TurnAudit,
        *,
        retriever: Callable[..., list[RetrievedChunk]] | None = None,
        practice_lookup: Callable[..., list[RagChunk]] = load_practice_candidates,
        memory_enabled: bool = True,
        submit_escalation: SubmitEscalation = escalate,
    ) -> None:
        self.moodle = moodle
        self.directory = directory
        self.context = context
        self.audit = audit
        self.audit.protect_content = context.protected or context.lesson.exam_active
        self._answer_bearing_chunks: set[int] = set()
        self.retriever = retriever if retriever is not None else retrieve
        self.practice_lookup = practice_lookup
        self.verified_refs: set[LessonRef] = set()
        self.memory_enabled = memory_enabled
        self.submit_escalation = submit_escalation

    @property
    def specs(self) -> tuple[ToolSpec, ...]:
        if self.memory_enabled:
            return TOOL_SPECS
        return tuple(spec for spec in TOOL_SPECS if spec.name not in _MEMORY_MODELS)

    @property
    def lesson_links(self) -> set[str]:
        refs = (*self.context.lesson_refs.values(), *self.verified_refs)
        return {ref.url.removeprefix("lesson:") for ref in refs}

    async def execute(
        self, call: ToolCallPart, *, prefetch_reading: bool = False
    ) -> ToolResultPart:
        name = call.name if call.name in _TOOL_MODELS else "unknown"
        started = monotonic()
        error_code = "INTERNAL"
        audit_arguments = call.arguments
        if name == "escalate_to_teacher":
            # Escalation descriptions belong in the teacher workflow only.
            audit_arguments = {}
        with span(f"tool.{name}") as step:
            try:
                result = await self._execute(call)
                error_code = (
                    json.loads(result.content)["error"]["code"]
                    if result.is_error
                    else None
                )
                if self.audit.capture_content:
                    self._capture_tool_io(name, audit_arguments, result, error_code)
                if self.audit.trace and not result.is_error and not prefetch_reading:
                    if name == "search_course_knowledge":
                        chunks = json.loads(result.content)["data"]["results"]
                        self.audit.trace.add_kcs(
                            code for chunk in chunks for code in chunk["kc_codes"]
                        )
                    elif name == "find_lesson_refs_for_kc":
                        self.audit.trace.add_kcs(
                            [json.loads(result.content)["data"]["kc"]["code"]]
                        )
                    elif name == "get_practice_problem":
                        self.audit.trace.add_kcs(
                            json.loads(result.content)["data"]["kc_codes"]
                        )
                    elif name == "save_student_memory" and call.arguments["kc_code"]:
                        self.audit.trace.add_kcs([call.arguments["kc_code"]])
                return result
            finally:
                if step:
                    step.set(
                        ok=error_code is None,
                        is_error=error_code is not None,
                        error_code=error_code,
                    )
                    if error_code:
                        step.status = "error"
                self.audit.tool(
                    name,
                    audit_arguments,
                    error_code,
                    round((monotonic() - started) * 1000),
                )

    def _capture_tool_io(
        self, name: str, arguments: dict, result: ToolResultPart, error: str | None
    ) -> None:
        payload = {"tool": name, "ok": not result.is_error, "error_code": error}
        if not self.audit.protect_content and name != "unknown":
            payload["input"] = arguments
        if result.is_error or name == "escalate_to_teacher":
            self.audit.payload("tool_io", payload)
            return
        output = json.loads(result.content)
        if name == "search_course_knowledge":
            for index, chunk in enumerate(output["data"]["results"]):
                if (
                    self.audit.protect_content
                    or chunk["chunk_id"] in self._answer_bearing_chunks
                ):
                    output["data"]["results"][index] = {"chunk_id": chunk["chunk_id"]}
            payload["output"] = output
        elif not self.audit.protect_content:
            payload["output"] = output
        if self.audit.protect_content:
            payload["withheld"] = True
        self.audit.payload("tool_io", payload)

    async def _execute(self, call: ToolCallPart) -> ToolResultPart:
        try:
            if call.name in _MEMORY_MODELS and not self.memory_enabled:
                return self._error(call.id, "INVALID_ARGUMENT")
            model, _ = _TOOL_MODELS[call.name]
            operation = model.model_validate(call.arguments)
        except (KeyError, ValidationError):
            return self._error(call.id, "INVALID_ARGUMENT")

        try:
            match operation:
                case Search():
                    source, data = "rag", await self._search(operation)
                case GetSection():
                    source, data = "db", await self._section(operation)
                case FindRefs():
                    source, data = "db", await self._refs(operation)
                case GetAttempt():
                    source, data = "moodle", self._attempt(operation)
                case GetPracticeProblem():
                    source, data = "rag", await self._practice(operation)
                    if data is None:
                        return self._error(call.id, "no_practice_problem")
                case GetMastery() | RecallMemory() | MemoryInput() | ResolveMemory():
                    source = "memory"
                    data = await run_in_threadpool(self._memory, operation)
                case EscalateToTeacher():
                    source = "moodle"
                    data = await self.submit_escalation(
                        self.moodle,
                        self.context.claims,
                        reason=operation.reason,
                        urgency=operation.urgency,
                        summary=operation.summary,
                        excerpt=self.context.request.message,
                        source="tool",
                    )
                    if data is None:
                        return self._error(call.id, "INTERNAL")
                    self.audit.record_teacher_notification(data)
        except MoodleError as exc:
            return self._error(call.id, exc.code)
        except MemoryRejected as exc:
            return self._error(call.id, exc.code)
        except (OSError, RuntimeError, SQLAlchemyError) as exc:
            logger.warning(
                "tutor_tool_failed trace_id=%s type=%s",
                self.audit.trace_id,
                type(exc).__name__,
            )
            return self._error(call.id, "INTERNAL")
        return ToolResultPart(
            call.id,
            json.dumps(
                {
                    "ok": True,
                    "data": data,
                    "meta": {
                        "source": source,
                        "as_of": datetime.now().astimezone().isoformat(),
                    },
                },
                ensure_ascii=False,
            ),
        )

    def _memory(
        self, args: GetMastery | RecallMemory | MemoryInput | ResolveMemory
    ) -> dict:
        ctx = self.context
        userid, courseid = ctx.claims.userid, ctx.claims.courseid
        with get_session() as db, db.begin():
            if isinstance(args, ResolveMemory):
                resolve_memory(db, userid, courseid, args.memory_id, args.evidence)
                return {"memory_id": args.memory_id, "status": "resolved"}

            requested = (
                ([args.kc_code] if args.kc_code is not None else [])
                if isinstance(args, MemoryInput)
                else args.kc_codes or []
            )
            allowed = {kc.code for kc in ctx.pack.kcs}
            if ctx.attempt:
                allowed.update(ctx.attempt.kc_codes)
            for code in set(requested) - allowed:
                if any(
                    self._find_kc(book.lesson_id, code) for book in ctx.lesson.books
                ):
                    allowed.add(code)
            if set(requested) - allowed:
                allowed.update(indexed_course_codes(db, courseid))
            if isinstance(args, MemoryInput):
                memory_id, deduplicated = save_memory(
                    db, userid, courseid, args, allowed
                )
                return {"memory_id": memory_id, "deduplicated": deduplicated}

            validate_codes(requested, allowed)
            if isinstance(args, GetMastery):
                return {"items": read_mastery(db, userid, courseid, args.kc_codes)}

            statuses = ["open", "resolved"] if args.include_resolved else ["open"]
            statement = select(StudentMemory).where(
                StudentMemory.userid == userid,
                StudentMemory.courseid == courseid,
                StudentMemory.type.in_(args.types),
                StudentMemory.status.in_(statuses),
                unexpired(datetime.now(UTC)),
            )
            if args.kc_codes is not None:
                statement = statement.where(StudentMemory.kc_code.in_(args.kc_codes))
            rows = db.scalars(
                statement.order_by(
                    StudentMemory.last_seen_at.desc(), StudentMemory.id.desc()
                ).limit(args.limit)
            )
            return {
                "items": [
                    {
                        "memory_id": row.id,
                        "type": row.type,
                        "kc_code": row.kc_code,
                        "content": f"<recalled_memory>{escape(redact_memory_pii(row.content))}</recalled_memory>",
                        "status": row.status,
                        "last_seen_at": row.last_seen_at.isoformat(),
                    }
                    for row in rows
                ]
            }

    @staticmethod
    def _error(call_id: str, code: str) -> ToolResultPart:
        content = {
            "ok": False,
            "error": {
                "code": code,
                "message": _ERROR_TEXT[code],
                "retryable": code == "TIMEOUT",
            },
        }
        return ToolResultPart(
            call_id, json.dumps(content, ensure_ascii=False), is_error=True
        )

    async def _search(self, args: Search) -> dict:
        ctx = self.context
        lesson = ctx.lesson
        books = {book.lesson_id: book.cmid for book in lesson.books}
        if lesson.lesson_id not in books and args.scope != "whole_course":
            raise MoodleError("NOT_FOUND")
        chunks = await run_in_threadpool(
            self.retriever,
            args.query,
            courseid=self.context.claims.courseid,
            scope=args.scope,
            finished_question_ids=lesson.finished_question_ids,
            current_lesson_id=lesson.lesson_id,
            source_types=args.source_types,
            kc_codes=args.kc_codes,
            top_k=args.top_k,
            lesson_order=list(books),
            allowed_lesson_ids=list(books),
        )
        candidates = {chunk.lesson_id for chunk in chunks if chunk.lesson_ref.anchor}

        async def mapped_sections(lesson_id: str) -> dict[str, str]:
            if lesson_id == lesson.lesson_id:
                book_context = lesson
            else:
                try:
                    book_context = await self._book_context(books[lesson_id], lesson_id)
                except MoodleError:
                    return {}
            return {section.anchor: section.title for section in book_context.sections}

        mapped = dict(
            zip(
                candidates,
                await asyncio.gather(
                    *(mapped_sections(lesson_id) for lesson_id in candidates)
                ),
                strict=True,
            )
        )
        results = []
        for chunk in chunks:
            cmid = books[chunk.lesson_id]
            anchor = chunk.lesson_ref.anchor
            if anchor and anchor in mapped[chunk.lesson_id]:
                ref = LessonRef(cmid, anchor, mapped[chunk.lesson_id][anchor])
                self.verified_refs.add(ref)
                ref_data = ref.data()
            else:
                ref_data = {
                    **asdict(chunk.lesson_ref),
                    "cmid": cmid,
                    "anchor": "",
                    "start_sec": None,
                    "end_sec": None,
                    "url": None,
                }
            results.append(
                {
                    "chunk_id": chunk.chunk_id,
                    "source_type": chunk.source_type,
                    "content_md": f"<retrieved>{escape(chunk.content_md)}</retrieved>",
                    "kc_codes": list(chunk.kc_codes),
                    "lesson_ref": ref_data,
                    "score": chunk.score,
                }
            )
            if self.audit.capture_content:
                self._capture_retrieval(chunk, cmid, ref_data["anchor"])
        return {"results": results}

    def _capture_retrieval(self, chunk: RetrievedChunk, cmid: int, anchor: str) -> None:
        if chunk.answer_bearing:
            self._answer_bearing_chunks.add(chunk.chunk_id)
        payload = {"chunk_id": chunk.chunk_id}
        if not (chunk.answer_bearing or self.audit.protect_content):
            payload.update(
                lesson_id=chunk.lesson_id,
                cmid=cmid,
                anchor=anchor,
                source_type=chunk.source_type,
                score=chunk.score,
                # Redact before slicing so a partial address cannot escape detection.
                excerpt=redact_payload_text(chunk.content_md)[:300],
                cited=False,
            )
        self.audit.payload("retrieval", payload)

    async def _practice(self, args: GetPracticeProblem) -> dict | None:
        ctx = self.context
        lesson = ctx.lesson
        books = {book.lesson_id: book.cmid for book in lesson.books}
        lesson_ids = list(books)
        if ctx.request.mode == "exercise":
            if lesson.lesson_id not in books:
                return None
            lesson_ids = lesson_ids[: lesson_ids.index(lesson.lesson_id) + 1]

        excluded = set(args.exclude_question_ids) | set(ctx.pack.practice_question_ids)
        if ctx.attempt is not None:
            excluded.add(ctx.attempt.question_id)
        difficulties = _PRACTICE_DIFFICULTIES[args.difficulty]
        candidates = await run_in_threadpool(
            self.practice_lookup,
            ctx.claims.courseid,
            lesson_ids,
            args.kc_code,
            difficulties,
            excluded,
        )
        for chunk in sorted(
            candidates, key=lambda row: difficulties.index(row.meta["difficulty"])
        ):
            _, _, body = chunk.content_md.partition("\n\n")
            stem, separator, solution = body.partition("\n\n**Lời giải:**\n\n")
            if separator and stem.strip() and solution.strip():
                return {
                    "question_id": chunk.question_id,
                    "stem_md": f"<retrieved>{escape(stem.strip())}</retrieved>",
                    "choices": [],
                    "correct_answer": None,
                    "solution_md": f"<retrieved>{escape(solution.strip())}</retrieved>",
                    "kc_codes": chunk.meta["kc_codes"],
                    "difficulty": chunk.meta["difficulty"],
                    "lesson_ref": await self._practice_ref(
                        chunk, books[chunk.lesson_id]
                    ),
                }
        return None

    async def _practice_ref(self, chunk: RagChunk, cmid: int) -> dict:
        anchor = chunk.meta.get("anchor")
        if anchor:
            if chunk.lesson_id == self.context.lesson.lesson_id:
                book_context = self.context.lesson
            else:
                try:
                    book_context = await self._book_context(cmid, chunk.lesson_id)
                except MoodleError:
                    book_context = None
            if book_context is not None:
                for section in book_context.sections:
                    if section.anchor == anchor:
                        ref = LessonRef(cmid, anchor, section.title)
                        self.verified_refs.add(ref)
                        return ref.data()
        return {
            **LessonRef(cmid, "", chunk.meta.get("section_title") or "").data(),
            "url": None,
        }

    async def _section(self, args: GetSection) -> dict:
        ref, section = await self.read_section(args.cmid, args.anchor)
        self.verified_refs.add(ref)
        return {
            "lesson_ref": ref.data(),
            "content_md": section.content_md,
            "kc_codes": section.kc_codes,
        }

    async def read_section(
        self, cmid: int, anchor: str
    ) -> tuple[LessonRef, LessonPackSection]:
        """Read the full mapped section, including when search returned only a chunk."""
        lesson, pack = await self._book(cmid)
        ref = lesson_section_refs(lesson, pack).get(anchor)
        if ref is None:
            raise MoodleError("NOT_FOUND")
        return ref, next(
            section for section in pack.sections if section.anchor == anchor
        )

    async def _book(self, cmid: int) -> tuple[LessonContext, LessonPack]:
        ctx = self.context
        book = next((book for book in ctx.lesson.books if book.cmid == cmid), None)
        if book is None:
            raise MoodleError("FORBIDDEN_SCOPE")
        if cmid == ctx.lesson.cmid:
            return ctx.lesson, ctx.pack
        lesson = await self._book_context(cmid, book.lesson_id)
        pack = await run_in_threadpool(get_pack, self.directory, lesson.lesson_id)
        return lesson, pack

    async def _book_context(self, cmid: int, lesson_id: str) -> LessonContext:
        ctx = self.context
        lesson = await self.moodle.lesson_context(cmid, ctx.claims.userid)
        if (lesson.courseid, lesson.cmid, lesson.lesson_id, lesson.module) != (
            ctx.claims.courseid,
            cmid,
            lesson_id,
            "book",
        ):
            raise MoodleError("FORBIDDEN_SCOPE")
        return lesson

    async def _refs(self, args: FindRefs) -> dict:
        ctx = self.context
        candidates = await asyncio.gather(
            *(
                run_in_threadpool(self._find_kc, book.lesson_id, args.kc_code)
                for book in ctx.lesson.books
            )
        )
        refs = []
        name = None
        for book, kc in zip(ctx.lesson.books, candidates, strict=True):
            if kc is None:
                continue
            name = kc.name
            if book.lesson_id == ctx.lesson.lesson_id:
                pack = ctx.pack
                section_refs = ctx.lesson_refs
            else:
                lesson, pack = await self._book(book.cmid)
                section_refs = lesson_section_refs(lesson, pack)
            for section in pack.sections:
                if (
                    section.anchor in kc.section_anchors
                    and section.anchor in section_refs
                ):
                    ref = section_refs[section.anchor]
                    self.verified_refs.add(ref)
                    refs.append(ref)
        if name is None:
            raise MoodleError("NOT_FOUND")
        return {
            "kc": {"code": args.kc_code, "name": name},
            "refs": [ref.data() for ref in refs],
        }

    def _find_kc(self, lesson_id: str, code: str) -> KcItem | None:
        try:
            pack = get_pack(self.directory, lesson_id)
        except MoodleError as exc:
            if exc.code == "NOT_FOUND":
                return None
            raise
        return next((kc for kc in pack.kcs if kc.code == code), None)

    def _attempt(self, args: GetAttempt) -> dict:
        ctx = self.context
        attempt = ctx.attempt
        if attempt is None or (args.attempt_id, args.slot) != (
            ctx.request.attempt_id,
            ctx.slot,
        ):
            raise MoodleError("FORBIDDEN_SCOPE")
        data = {
            "attempt_state": attempt.attempt_state,
            "question": {
                "question_id": attempt.question_id,
                "type": attempt.question_type,
                "stem_md": attempt.question_text,
                "choices": attempt.choices,
            },
            "student_response": f"<student_response>{escape(redact_pii(attempt.student_response))}</student_response>",
            "tries": attempt.attempts_count,
            "kc_codes": attempt.kc_codes,
        }
        if not ctx.protected:
            data.update(
                correct_answer=attempt.correct_answer, solution_md=attempt.solution
            )
        else:
            self.audit.guard("G3", "ANSWER_HIDDEN", "withhold")
        return data
