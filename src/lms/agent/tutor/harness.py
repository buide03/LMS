"""Run provider-neutral model turns and gate exercise output before delivery."""

import asyncio
import logging
from dataclasses import dataclass

from starlette.concurrency import run_in_threadpool

from lms.agent.tutor.context_builder import TurnContext
from lms.agent.tutor.moodle_client import MoodleError
from lms.agent.tutor.tools import TOOL_SPECS, TutorTools
from lms.core import llm
from lms.core.config import ProviderName

logger = logging.getLogger(__name__)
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


def _model_turn(
    task: str,
    system: list[llm.TextPart],
    messages: list[llm.Message],
    provider: ProviderName | None,
    max_tokens: int,
    *,
    reading: bool,
) -> tuple[llm.LLMResponse, list[str]]:
    options = {
        "system": system,
        "messages": messages,
        "provider": provider,
        "max_tokens": max_tokens,
        "tools": TOOL_SPECS,
    }
    if not reading:
        response = llm.create(task, **options)
        return response, [response.text]
    with llm.stream(task, **options) as stream:
        fragments = list(stream.text_stream)
        response = stream.get_final_message()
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


async def _leak_checker(tools: TutorTools, answer: str) -> bool:
    """Ask Moodle to compare against the private answer for the verified slot."""
    ctx = tools.context
    assert ctx.request.attempt_id is not None and ctx.slot is not None
    try:
        result = await tools.moodle.attempt_detail(
            ctx.request.attempt_id,
            ctx.slot,
            ctx.claims.userid,
            ctx.claims.cmid,
            candidate=answer,
        )
    except MoodleError:
        return True
    return result.answer_leak is not False


async def run_turn(
    tools: TutorTools,
    history: list[llm.Message],
    provider: ProviderName | None,
) -> TurnResult:
    ctx = tools.context
    initial = [*history, ctx.user_message]
    messages = initial.copy()
    reading = ctx.request.mode == "reading"
    task = "tutor_chat" if reading else "tutor_explain"
    max_tokens = MAX_TOKENS
    fallback = INCOMPLETE
    for index in range(MAX_MODEL_TURNS):
        try:
            response, fragments = await run_in_threadpool(
                _model_turn,
                task,
                ctx.system,
                messages.copy(),
                provider,
                max_tokens,
                reading=reading,
            )
        except llm.LLMRefusal:
            logger.info("guard_event rule=llm_refusal action=fallback")
            fallback = REFUSAL
            break
        except llm.LLMTruncated:
            if max_tokens == MAX_TOKENS and index + 1 < MAX_MODEL_TURNS:
                max_tokens *= 2
                continue
            break

        provider = response.provider
        messages.append(response.assistant_message)
        max_tokens = MAX_TOKENS
        if response.stop == "tool_use":
            if index + 1 == MAX_MODEL_TURNS:
                break
            results = await asyncio.gather(
                *(tools.execute(call) for call in response.tool_calls)
            )
            messages.append(llm.Message("user", results))
            continue
        if not response.text.strip():
            break
        if ctx.protected and await _leak_checker(tools, response.text):
            logger.info("guard_event rule=answer_leak action=fallback")
            fallback = _safe_reply(ctx)
            break
        return TurnResult(fragments, messages, provider)
    return TurnResult(
        [fallback],
        [*initial, llm.Message("assistant", [llm.TextPart(fallback)])],
        provider,
    )
