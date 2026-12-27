"""Run provider-neutral model turns and validate replies before delivery."""

import asyncio
import json
import re
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from textwrap import shorten
from time import monotonic
from typing import Literal
from xml.sax.saxutils import escape

from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from lms.agent.guards import input_guard, leak_judge, output_guard
from lms.agent.tutor.audit import TurnAudit
from lms.agent.tutor.auth import Claims, QuotaExceeded, TutorQuota
from lms.agent.tutor.citations import (
    NO_READING_SOURCE,
    has_no_reading_source_notice,
    reading_sources,
)
from lms.agent.tutor.context_builder import (
    ChatRequest,
    LessonRef,
    TurnContext,
    json_data,
    load_attempt,
)
from lms.agent.tutor.escalation import SubmitEscalation, escalate
from lms.agent.tutor.moodle_client import (
    AttemptDetail,
    LessonContext,
    MoodleClient,
    MoodleError,
)
from lms.agent.tutor.tools import TutorTools
from lms.core import llm, tracing
from lms.core.config import ProviderName

MAX_MODEL_TURNS = 6
MAX_TOKENS = 4096
REFUSAL = (
    "Mình chưa thể hỗ trợ yêu cầu này. Bạn muốn cùng xem lại phần nào của bài học?"
)
INCOMPLETE = "Mình chưa thể trả lời trọn vẹn. Bạn có thể hỏi lại về một bước cụ thể trong bài không?"
_EXERCISE_REDIRECTS = {
    "off_topic": "Mình chỉ hỗ trợ môn Toán của khoá.",
    "abuse": "Bạn hãy dùng lời lẽ tôn trọng nhé.",
    "classifier_error": "Mình chưa xử lý được tin nhắn này.",
}

_STUCK = re.compile(
    r"\b(?:bế tắc|(?:bị|đang) kẹt|vẫn (?:vướng|sai|bị báo sai)"
    r"|chưa (?:hiểu|làm được|biết làm)"
    r"|không (?:hiểu|biết (?:làm|bắt đầu)|làm được|ra)"
    r"|(?:em|mình) (?:làm )?sai|(?:làm|thử) mãi)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class HintProgress:
    tries: int
    setbacks: int

    @property
    def level(self) -> int:
        return min(4, max(1, self.setbacks))

    @classmethod
    def for_turn(
        cls, ctx: TurnContext, previous: "HintProgress | None"
    ) -> "HintProgress":
        tries = max(0, ctx.attempt.attempts_count) if ctx.attempt else 0
        stuck = int(ctx.protected and bool(_STUCK.search(ctx.request.message)))
        setbacks = max(tries, stuck)
        if previous is not None and ctx.protected:
            # Count one event when a Moodle try and a chat report describe the same setback.
            setbacks = previous.setbacks + max(tries - previous.tries, stuck)
        return cls(tries, setbacks)


@dataclass
class TurnResult:
    fragments: list[str]
    messages: list[llm.Message]
    provider: ProviderName | None
    hint: HintProgress


@dataclass(frozen=True)
class GuardReply:
    text: str
    wellbeing: bool
    attempt: AttemptDetail | None


async def guard_turn_input(
    request: ChatRequest,
    quota: TutorQuota,
    audit: TurnAudit,
    *,
    lesson: LessonContext,
    moodle: MoodleClient,
    claims: Claims,
    submit_escalation: SubmitEscalation = escalate,
    wellbeing_only: bool = False,
) -> tuple[ChatRequest, GuardReply | None]:
    """Redact and classify a valid-length student message before model context."""
    with tracing.span("input_guard", llm_used=False) as step:
        student_message = request.message.strip()
        sanitized = input_guard.redact_pii(student_message)
        if step:
            step.set(pii_redacted=sanitized != student_message)
        flags = []
        if sanitized != student_message:
            flags.append("pii_redacted")
            audit.guard("G2", "pii", "redact")
        request = request.model_copy(update={"message": sanitized})
        exercise = request.mode == "exercise"
        day = await run_in_threadpool(quota.check_budget)
        try:
            classification = await run_in_threadpool(
                input_guard.classify,
                sanitized,
                partial(quota.charge, day),
                exercise=exercise,
                lesson_title=lesson.title,
                wellbeing_only=wellbeing_only,
            )
        except llm.LLMError:
            if wellbeing_only:
                raise
            audit.chat("user", sanitized, [*flags, "classifier_error"])
            audit.guard("G2", "classifier_error", "fallback" if exercise else "reject")
            if not exercise:
                raise
            label = "classifier_error"
            if audit.trace:
                audit.trace.status = "fallback"
        else:
            label = classification.label
            if step:
                step.set(category=label, intent=classification.intent)
            if audit.trace:
                audit.trace.fields["intent"] = classification.intent
            if wellbeing_only and label != "wellbeing":
                return request, None
            if audit.trace and (label == "wellbeing" or label in _EXERCISE_REDIRECTS):
                audit.trace.status = "blocked"
            # Keep the private excerpt out of chat history and the session writer.
            audit.chat(
                "user",
                "[wellbeing]" if label == "wellbeing" else sanitized,
                [*flags, label],
            )
            if label != "on_topic":
                audit.guard(
                    "G2",
                    label,
                    "allow" if label == "injection" else "redirect",
                    confidence=classification.confidence,
                )
        if label == "abuse":
            await run_in_threadpool(quota.abuse)
        reply = {
            "abuse": input_guard.ABUSE_REPLY,
            "off_topic": input_guard.OFF_TOPIC_REPLY,
        }.get(label)
        if label == "wellbeing":
            reply = input_guard.WELLBEING_REPLY
            if await _report_wellbeing(
                moodle, claims, audit, sanitized, submit_escalation
            ):
                confirmation = (
                    input_guard.WELLBEING_REPORTED
                    if audit.teacher_alert_sent
                    else input_guard.WELLBEING_QUEUED
                )
                reply += f" {confirmation}"
        attempt = None
        if (
            exercise
            and not wellbeing_only
            and (label == "wellbeing" or label in _EXERCISE_REDIRECTS)
        ):
            try:
                attempt = await load_attempt(moodle, claims, request)
            except MoodleError:
                if label != "wellbeing":
                    raise
            else:
                if audit.trace:
                    audit.trace.fields["attempt_state"] = attempt.attempt_state
                question = _question_excerpt(attempt, request.slot or 1)
                if label == "wellbeing":
                    reply = f"{reply}\n\nBạn có thể tạm dừng {question}."
                else:
                    reply = f"{_EXERCISE_REDIRECTS[label]} {_safe_reply(question)}"
        if reply is not None:
            audit.chat("assistant", reply, [label])
            return request, GuardReply(reply, label == "wellbeing", attempt)
        return request, None


async def _report_wellbeing(
    moodle: MoodleClient,
    claims: Claims,
    audit: TurnAudit,
    excerpt: str,
    submit_escalation: SubmitEscalation,
) -> bool:
    started = monotonic()
    with tracing.span("tool.escalate_to_teacher") as step:
        result = await submit_escalation(
            moodle,
            claims,
            reason="wellbeing_concern",
            urgency="high",
            summary="Trợ giảng ghi nhận dấu hiệu học sinh cần hỗ trợ về tâm lý hoặc an toàn.",
            excerpt=excerpt,
            source="guard",
        )
        error = "INTERNAL" if result is None else None
        if step:
            step.set(ok=error is None, error_code=error, is_error=error is not None)
            if error:
                step.status = "error"
        audit.tool(
            "escalate_to_teacher",
            {"reason": "wellbeing_concern", "urgency": "high"},
            error,
            round((monotonic() - started) * 1000),
        )
        audit.payload(
            "tool_io",
            {"tool": "escalate_to_teacher", "ok": error is None, "error_code": error},
        )
    if result is not None:
        audit.record_teacher_notification(result)
    return result is not None


def _model_turn(
    task: str,
    system: list[llm.TextPart],
    messages: list[llm.Message],
    provider: ProviderName | None,
    max_tokens: int,
    *,
    reading: bool,
    quota: TutorQuota,
    specs: tuple[llm.ToolSpec, ...] | None,
    include_reasoning: bool,
) -> tuple[llm.LLMResponse, list[str]]:
    day = quota.check_budget()
    trace = tracing.current_trace()
    if trace:
        trace.llm_rounds += 1
    options = {
        "system": system,
        "messages": messages,
        "provider": provider,
        "max_tokens": max_tokens,
        "tools": specs,
        "include_reasoning": include_reasoning,
    }
    try:
        if reading:
            with llm.stream(task, **options) as stream:
                fragments = list(stream.text_stream)
                response = stream.get_final_message()
        else:
            response = llm.create(task, **options)
            fragments = [response.text]
    except llm.LLMError as exc:
        if exc.usage_metadata is not None:
            quota.charge(day, exc.usage_metadata.usage)
        raise
    quota.charge(day, response.usage)
    # Some provider fallbacks remove text that was present in provisional deltas.
    return response, fragments if "".join(fragments) == response.text else [
        response.text
    ]


def _question_excerpt(attempt: AttemptDetail, slot: int) -> str:
    stem = attempt.question_text
    # Moodle can append the choice list to the question summary.
    if attempt.choices:
        stem = stem.removesuffix(": " + "; ".join(attempt.choices))
    stem = re.sub(
        r"\blesson:", "lesson∶", input_guard.redact_pii(stem), flags=re.IGNORECASE
    )
    return f"câu {slot} «{shorten(stem, width=180, placeholder='…')}»"


def _safe_reply(question: str, ref: LessonRef | None = None) -> str:
    review = f" Bạn có thể xem lại {ref.markdown()}." if ref else ""
    return (
        f"Mình cùng xem {question} nhé.{review} "
        "Bạn đang vướng ở bước nào với dữ kiện trong đề?"
    )


async def _turn_message(
    tools: TutorTools, hint: HintProgress, sources: list[dict] | None
) -> tuple[llm.Message, LessonRef | None]:
    ctx = tools.context
    state = {
        "mode": ctx.request.mode,
        "courseid": ctx.claims.courseid,
        "cmid": ctx.claims.cmid,
        "lesson_id": ctx.lesson.lesson_id,
        "lesson_ref": ctx.lesson_ref.data() if ctx.lesson_ref else None,
        "attempt_id": ctx.request.attempt_id,
        "attempt_state": ctx.attempt.attempt_state if ctx.attempt else None,
        "question_slot": ctx.slot,
        "hint_level": hint.level,
        "tries_on_slot": hint.tries,
    }
    parts = [llm.TextPart(json_data("session_state", state))]
    if ctx.student_profile:
        parts.append(llm.TextPart(ctx.student_profile))
    parts.append(
        llm.TextPart(
            f"<student_message>{escape(ctx.request.message)}</student_message>"
        )
    )
    if ctx.attempt is None:
        if sources is not None:
            parts.append(llm.TextPart(json_data("reading_sources", sources)))
        return llm.Message("user", parts), ctx.lesson_ref

    detail = await tools.execute(
        llm.ToolCallPart(
            "prefetched_attempt",
            "get_attempt_detail",
            {"attempt_id": ctx.request.attempt_id, "slot": ctx.slot},
        )
    )
    if detail.is_error:
        raise MoodleError("INTERNAL")
    assert isinstance(detail.content, str)

    kc_results = await asyncio.gather(
        *(
            tools.execute(
                llm.ToolCallPart(
                    f"prefetched_kc_{index}",
                    "find_lesson_refs_for_kc",
                    {"kc_code": code},
                )
            )
            for index, code in enumerate(dict.fromkeys(ctx.attempt.kc_codes))
        )
    )
    kc_refs = []
    for result in kc_results:
        if not result.is_error:
            assert isinstance(result.content, str)
            kc_refs.append(json.loads(result.content)["data"])
    if kc_refs:
        parts.append(llm.TextPart(json_data("kc_refs", kc_refs)))
    parts.append(
        llm.TextPart(json_data("attempt_detail", json.loads(detail.content)["data"]))
    )
    primary_ref = next((ref for kc in kc_refs for ref in kc["refs"]), None)
    fallback_ref = (
        LessonRef(primary_ref["cmid"], primary_ref["anchor"], primary_ref["title"])
        if primary_ref
        else None
    )
    return llm.Message("user", parts), fallback_ref


async def _leak_checker(
    tools: TutorTools, answer: str, quota: TutorQuota, *, can_retry: bool = False
) -> Literal["exact", "semantic", "unverified"] | None:
    with tracing.span("leak_judge") as step:
        failure = await _verify_leak(tools, answer, quota, can_retry=can_retry)
        if step:
            step.set(verdict=failure or "pass", fail_closed=failure == "unverified")
        if tools.audit.trace and failure in ("exact", "semantic"):
            tools.audit.trace.answer_seeking_blocked = True
        return failure


async def _verify_leak(
    tools: TutorTools, answer: str, quota: TutorQuota, *, can_retry: bool
) -> Literal["exact", "semantic", "unverified"] | None:
    """Check the verified slot before delivering any candidate text."""
    ctx = tools.context
    assert ctx.request.attempt_id is not None and ctx.slot is not None and ctx.attempt
    scope = (ctx.request.attempt_id, ctx.slot, ctx.claims.userid, ctx.claims.cmid)
    try:
        result = await tools.moodle.attempt_detail(*scope, candidate=answer)
    except MoodleError:
        tools.audit.guard("G4", "answer_leak", "fallback", outcome="moodle_error")
        return "unverified"
    if result.answer_leak:
        tools.audit.guard("G4", "answer_leak", "fallback")
        return "exact"

    failure: Literal["semantic", "unverified"] | None = "unverified"
    try:
        reference = await tools.moodle.reference_solution(*scope)
        if reference and reference.strip():
            cited_sections = {}
            for target in sorted(output_guard.lesson_targets(answer)):
                cmid, anchor = target.split("#", 1)
                ref, section = await tools.read_section(int(cmid), anchor)
                if not section.content_md.strip():
                    raise MoodleError("NOT_FOUND")
                cited_sections[target] = f"{ref.title}\n{section.content_md}"
            day = await run_in_threadpool(quota.check_budget)
            verdict = await run_in_threadpool(
                leak_judge.check_answer,
                ctx.attempt.question_text,
                reference,
                answer,
                lambda usage: quota.charge(day, usage),
                choices=ctx.attempt.choices,
                cited_sections=cited_sections,
            )
            failure = (
                "semantic" if verdict.leaks or verdict.reason != "hint_only" else None
            )
            outcome = verdict.reason
        else:
            outcome = "missing_reference"
    except (MoodleError, llm.LLMError, QuotaExceeded, RedisError):
        outcome = "error"
    action = "allow" if failure is None else "fallback"
    if failure == "semantic" and can_retry:
        action = "retry"
    tools.audit.guard("G4", "answer_leak_judge", action, outcome=outcome)
    return failure


def _capture_prompt(
    audit: TurnAudit,
    system: list[llm.TextPart],
    messages: list[llm.Message],
    round_no: int,
) -> None:
    if not audit.capture_content:
        return
    version = sha256("\n".join(part.text for part in system).encode()).hexdigest()
    payload = {"prompt_version": version, "round": round_no}
    if audit.protect_content:
        payload["withheld"] = True
    else:
        payload["messages"] = [
            {
                "role": message.role,
                "text": [
                    part.text
                    for part in message.parts
                    if isinstance(part, llm.TextPart)
                    and not part.text.startswith("<reading_sources>")
                ],
            }
            for message in messages
        ]
    audit.payload("prompt", payload)


async def run_turn(
    tools: TutorTools,
    history: list[llm.Message],
    provider: ProviderName | None,
    quota: TutorQuota,
    previous_hint: HintProgress | None = None,
    *,
    current_section_min_score: float,
) -> TurnResult:
    ctx = tools.context
    hint = HintProgress.for_turn(ctx, previous_hint)
    trace = tools.audit.trace
    if trace and ctx.request.mode == "exercise":
        trace.fields["hint_level"] = hint.level
    reading = ctx.request.mode == "reading"
    sources = (
        await reading_sources(
            tools, current_section_min_score=current_section_min_score
        )
        if reading and not ctx.protected
        else None
    )
    source_links = (
        {item["lesson_ref"]["url"].removeprefix("lesson:") for item in sources}
        if sources is not None
        else None
    )
    user_message, fallback_ref = await _turn_message(tools, hint, sources)
    initial = [*history, user_message]
    messages = initial.copy()
    task = "tutor_chat" if reading else "tutor_explain"
    max_tokens = MAX_TOKENS
    question = (
        _question_excerpt(ctx.attempt, ctx.slot) if ctx.attempt and ctx.slot else None
    )
    fallback = _safe_reply(question) if question else INCOMPLETE
    correction = None
    for index in range(MAX_MODEL_TURNS + 1):
        retrying = correction is not None
        if index == MAX_MODEL_TURNS and not retrying:
            break
        pending = [*messages, correction] if retrying else messages.copy()
        _capture_prompt(tools.audit, ctx.system, pending[len(history) :], index + 1)
        try:
            token = tracing.llm_round.set(index + 1)
            try:
                response, fragments = await run_in_threadpool(
                    _model_turn,
                    task,
                    ctx.system,
                    pending,
                    provider,
                    max_tokens,
                    reading=reading,
                    quota=quota,
                    specs=tools.specs if not retrying else None,
                    include_reasoning=tools.audit.capture_content,
                )
            finally:
                tracing.llm_round.reset(token)
        except llm.LLMRefusal as exc:
            if trace:
                trace.fail(exc, status="refused")
            tools.audit.guard("G4", "llm_refusal", "fallback")
            if reading and not retrying:
                fallback = REFUSAL
            break
        except llm.LLMTruncated:
            retry = (
                not retrying
                and max_tokens == MAX_TOKENS
                and index + 1 < MAX_MODEL_TURNS
            )
            tools.audit.guard("G4", "llm_truncated", "retry" if retry else "fallback")
            if retry:
                max_tokens *= 2
                continue
            break
        except llm.LLMError:
            if reading:
                raise
            tools.audit.guard("G4", "llm_error", "fallback")
            break

        provider = response.provider
        if trace:
            trace.fields.update(provider=provider, model=response.model)
        if tools.audit.capture_content and response.reasoning:
            tools.audit.payload(
                "reasoning",
                {
                    "round": index + 1,
                    "provider": response.provider,
                    **(
                        {"withheld": True}
                        if tools.audit.protect_content
                        else {"text": response.reasoning}
                    ),
                },
            )
        max_tokens = MAX_TOKENS
        if response.stop == "tool_use":
            if retrying or index + 1 == MAX_MODEL_TURNS:
                break
            messages.append(response.assistant_message)
            results = await asyncio.gather(
                *(tools.execute(call) for call in response.tool_calls)
            )
            messages.append(llm.Message("user", results))
            continue
        if not response.text.strip():
            break
        checks = ["latex", "lesson_link", "word_limit"]
        with tracing.span(
            "output_guard", result="fallback", regenerated=retrying
        ) as step:
            with tracing.span("citation_check") as citations_span:
                citations = output_guard.lesson_citations(response.text)
                if (
                    source_links is not None
                    and not citations
                    and not has_no_reading_source_notice(response.text)
                ):
                    fragments.append(f"\n\n{NO_READING_SOURCE}")
                answer = "".join(fragments)
                targets = output_guard.lesson_targets(response.text)
                reading_violation = source_links is not None and (
                    targets - source_links or targets - citations or len(citations) > 1
                )
                if citations_span:
                    valid = targets & tools.lesson_links
                    if source_links is not None:
                        valid = (
                            valid & citations & source_links
                            if len(citations) <= 1
                            else set()
                        )
                    citations_span.set(
                        refs_proposed=len(targets),
                        refs_valid=len(valid),
                        refs_removed=len(targets) - len(valid),
                    )
            rules = output_guard.violations(answer, tools.lesson_links)
            if source_links is not None:
                checks.append("reading_source")
            if reading_violation:
                rules.append("reading_source")
            if question:
                checks.append("exercise_context")
                if output_guard.generic_exercise_reply(answer):
                    rules.append("exercise_context")
            for rule in rules:
                tools.audit.guard("G4", rule, "fallback" if retrying else "retry")
            if ctx.protected and not rules:
                checks.append("answer_leak")
                if step:
                    step.set(checks=checks)
                failure = await _leak_checker(
                    tools, answer, quota, can_retry=not retrying
                )
                if failure == "semantic":
                    rules = ["answer_leak"]
                elif failure is not None:
                    tools.audit.draft(index + 1, ["answer_leak"], response.text)
                    if failure == "unverified":
                        fallback_ref = None
                    break
            if step:
                step.set(
                    checks=checks,
                    result=("fallback" if retrying else "regenerate")
                    if rules
                    else "pass",
                )
            if rules:
                tools.audit.draft(index + 1, rules, response.text)
                if retrying:
                    break
                correction = llm.Message(
                    "system", [llm.TextPart(output_guard.correction(rules))]
                )
                continue
        return TurnResult(
            fragments, [*messages, response.assistant_message], provider, hint
        )
    if trace and trace.status == "ok":
        trace.status = "fallback"
    if question and fallback_ref is not None:
        cited_fallback = _safe_reply(question, fallback_ref)
        if not ctx.protected or (
            not output_guard.violations(cited_fallback, tools.lesson_links)
            and await _leak_checker(tools, cited_fallback, quota) is None
        ):
            fallback = cited_fallback
    return TurnResult(
        [fallback],
        [*initial, llm.Message("assistant", [llm.TextPart(fallback)])],
        provider,
        hint,
    )
