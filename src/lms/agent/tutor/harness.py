"""Run provider-neutral model turns and validate replies before delivery."""

import asyncio
import json
from dataclasses import dataclass
from functools import partial

from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from lms.agent.guards import input_guard, leak_judge, output_guard
from lms.agent.tutor.audit import TurnAudit
from lms.agent.tutor.auth import QuotaExceeded, TutorQuota
from lms.agent.tutor.context_builder import ChatRequest, TurnContext, json_data
from lms.agent.tutor.moodle_client import MoodleError
from lms.agent.tutor.tools import TOOL_SPECS, TutorTools
from lms.core import llm
from lms.core.config import ProviderName

MAX_MODEL_TURNS = 6
MAX_TOKENS = 4096
REFUSAL = (
    "Mình chưa thể hỗ trợ yêu cầu này. Bạn muốn cùng xem lại phần nào của bài học?"
)
INCOMPLETE = "Mình chưa thể trả lời trọn vẹn. Bạn có thể hỏi lại về một bước cụ thể trong bài không?"


@dataclass
class TurnResult:
    fragments: list[str]
    messages: list[llm.Message]
    provider: ProviderName | None


async def guard_turn_input(
    request: ChatRequest, quota: TutorQuota, audit: TurnAudit
) -> tuple[ChatRequest, str | None]:
    """Redact and classify a valid-length student message before model context."""
    student_message = request.message.strip()
    sanitized = input_guard.redact_pii(student_message)
    flags = []
    if sanitized != student_message:
        flags.append("pii_redacted")
        audit.guard("G2", "pii", "redact")
    request = request.model_copy(update={"message": sanitized})
    day = await run_in_threadpool(quota.check_budget)
    try:
        classification = await run_in_threadpool(
            input_guard.classify, sanitized, partial(quota.charge, day)
        )
    except llm.LLMError:
        audit.chat("user", sanitized, [*flags, "classifier_error"])
        audit.guard("G2", "classifier_error", "reject")
        raise
    label = classification.label
    audit.chat("user", sanitized, [*flags, label])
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
        "wellbeing": input_guard.WELLBEING_REPLY,
        "abuse": input_guard.ABUSE_REPLY,
        "off_topic": input_guard.OFF_TOPIC_REPLY,
    }.get(label)
    if reply is not None:
        audit.chat("assistant", reply, [label])
    return request, reply


def _model_turn(
    task: str,
    system: list[llm.TextPart],
    messages: list[llm.Message],
    provider: ProviderName | None,
    max_tokens: int,
    *,
    reading: bool,
    quota: TutorQuota,
    allow_tools: bool,
) -> tuple[llm.LLMResponse, list[str]]:
    day = quota.check_budget()
    options = {
        "system": system,
        "messages": messages,
        "provider": provider,
        "max_tokens": max_tokens,
        "tools": TOOL_SPECS if allow_tools else None,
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


def _safe_reply(context: TurnContext) -> str:
    link = "mục liên quan"
    if ref := context.lesson_ref:
        link = f"[📖 mục liên quan](lesson:{ref.cmid}#{ref.anchor})"
    return (
        f"Câu này bạn thử tự làm thêm một chút nhé. Mình gợi ý: hãy xem lại {link}. "
        "Nếu vẫn vướng, bạn mô tả bước bạn đang làm để mình xem cùng."
    )


async def _leak_checker(tools: TutorTools, answer: str, quota: TutorQuota) -> bool:
    """Check the verified slot before delivering any candidate text."""
    ctx = tools.context
    assert ctx.request.attempt_id is not None and ctx.slot is not None and ctx.attempt
    scope = (ctx.request.attempt_id, ctx.slot, ctx.claims.userid, ctx.claims.cmid)
    try:
        result = await tools.moodle.attempt_detail(*scope, candidate=answer)
    except MoodleError:
        tools.audit.guard("G4", "answer_leak", "fallback", outcome="moodle_error")
        return True
    if result.answer_leak is not None:
        if result.answer_leak:
            tools.audit.guard("G4", "answer_leak", "fallback")
        return result.answer_leak

    blocked = True
    try:
        reference = await tools.moodle.reference_solution(*scope)
        if reference and reference.strip():
            day = await run_in_threadpool(quota.check_budget)
            blocked = await run_in_threadpool(
                leak_judge.leaks_answer,
                ctx.attempt.question_text,
                reference,
                answer,
                lambda usage: quota.charge(day, usage),
            )
            outcome = "judged"
        else:
            outcome = "missing_reference"
    except (MoodleError, llm.LLMError, QuotaExceeded, RedisError):
        outcome = "error"
    tools.audit.guard(
        "G4", "answer_leak_judge", "fallback" if blocked else "allow", outcome=outcome
    )
    return blocked


async def run_turn(
    tools: TutorTools,
    history: list[llm.Message],
    provider: ProviderName | None,
    quota: TutorQuota,
) -> TurnResult:
    ctx = tools.context
    user_message = ctx.user_message
    if ctx.request.attempt_id is not None:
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
        user_message = llm.Message(
            "user",
            [
                *user_message.parts,
                llm.TextPart(
                    json_data("attempt_detail", json.loads(detail.content)["data"])
                ),
            ],
        )
    initial = [*history, user_message]
    messages = initial.copy()
    reading = ctx.request.mode == "reading"
    task = "tutor_chat" if reading else "tutor_explain"
    max_tokens = MAX_TOKENS
    fallback = INCOMPLETE
    correction = None
    for index in range(MAX_MODEL_TURNS + 1):
        retrying = correction is not None
        if index == MAX_MODEL_TURNS and not retrying:
            break
        pending = [*messages, correction] if retrying else messages.copy()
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
                allow_tools=not retrying,
            )
        except llm.LLMRefusal:
            tools.audit.guard("G4", "llm_refusal", "fallback")
            if not retrying:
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

        provider = response.provider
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
        if ctx.protected and await _leak_checker(tools, response.text, quota):
            fallback = _safe_reply(ctx)
            break
        if rules := output_guard.violations(response.text, tools.lesson_links):
            for rule in rules:
                tools.audit.guard("G4", rule, "fallback" if retrying else "retry")
            if retrying:
                break
            fallback = _safe_reply(ctx)
            correction = llm.Message(
                "system", [llm.TextPart(output_guard.correction(rules))]
            )
            continue
        return TurnResult(fragments, [*messages, response.assistant_message], provider)
    return TurnResult(
        [fallback],
        [*initial, llm.Message("assistant", [llm.TextPart(fallback)])],
        provider,
    )
