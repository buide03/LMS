"""Send timed waves of reading-mode Tutor chat turns using test credentials."""

import argparse
import asyncio
import json
import math
import os
import random
import subprocess
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import httpx

INTERVAL_S = 60
MINT_TIMEOUT_S = 30
CORPUS = Path(__file__).resolve().parents[2] / "evals" / "rag" / "corpus.json"


@dataclass(frozen=True, slots=True)
class Turn:
    seconds: float
    empty: bool
    error: str | None


def _percentile(sorted_values: list[float], percentile: float) -> float:
    return sorted_values[math.ceil(percentile * len(sorted_values)) - 1]


def summarize(turns: list[Turn]) -> dict:
    latencies = sorted(turn.seconds for turn in turns)
    errors = sum(turn.error is not None for turn in turns)
    return {
        "requests": len(turns),
        "p50_s": round(_percentile(latencies, 0.50), 3),
        "p95_s": round(_percentile(latencies, 0.95), 3),
        "max_s": round(latencies[-1], 3),
        "errors": errors,
        "error_rate": errors / len(turns),
        "http_5xx": sum((turn.error or "").startswith("http_5") for turn in turns),
        "empty_turns": sum(turn.empty for turn in turns),
    }


async def chat_turn(
    client: httpx.AsyncClient,
    url: str,
    token: str,
    session: str,
    cmid: int,
    question: str,
    timeout_s: float,
) -> Turn:
    start = perf_counter()
    has_text = False
    error = "incomplete_stream"
    try:
        async with (
            asyncio.timeout(timeout_s),
            client.stream(
                "POST",
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "text/event-stream",
                },
                json={
                    "session_id": session,
                    "mode": "reading",
                    "cmid": cmid,
                    "message": question,
                },
            ) as response,
        ):
            if not response.is_success:
                return Turn(
                    perf_counter() - start, True, f"http_{response.status_code}"
                )
            event = "message"
            data: list[str] = []
            async for line in response.aiter_lines():
                if line.startswith("event:"):
                    event = line.removeprefix("event:").strip()
                elif line.startswith("data:"):
                    data.append(line.removeprefix("data:").removeprefix(" "))
                elif not line:
                    if event == "error":
                        error = "sse_error"
                    elif event == "done" and error == "incomplete_stream":
                        error = None
                    elif (
                        event in ("delta", "message")
                        and data
                        and error == "incomplete_stream"
                    ):
                        payload = json.loads("\n".join(data))
                        if not isinstance(payload, str):
                            raise ValueError("Expected a text delta")
                        has_text |= bool(payload.strip())
                    event, data = "message", []
    except TimeoutError:
        error = "timeout"
    except httpx.HTTPError:
        error = "transport_error"
    except ValueError:
        error = "invalid_stream"
    return Turn(perf_counter() - start, not has_text, error)


async def mint_tokens(command: str, students: int, cmid: int, minute: int) -> list[str]:
    env = os.environ | {
        "LMS_LOAD_STUDENTS": str(students),
        "LMS_LOAD_CMID": str(cmid),
        "LMS_LOAD_MINUTE": str(minute),
    }
    # Run the operator's command locally. Tokens stay in memory.
    stdout = await asyncio.to_thread(_run_mint, command, env)
    tokens = stdout.split()
    if len(tokens) != students:
        raise ValueError(f"Mint command must return {students} tokens per minute")
    return tokens


def _run_mint(command: str, env: dict[str, str]) -> str:
    try:
        return subprocess.run(
            command,
            shell=True,
            check=True,
            capture_output=True,
            encoding="utf-8",
            env=env,
            timeout=MINT_TIMEOUT_S,
        ).stdout
    except (subprocess.SubprocessError, OSError) as exc:
        raise ValueError("Mint command failed") from exc


async def run_load(args: argparse.Namespace) -> dict:
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    questions = [
        section["query"] for lesson in corpus for section in lesson["sections"]
    ]
    rng = random.Random(args.seed)
    sessions = [str(uuid4()) for _ in range(args.students)]
    supplied = (
        args.tokens_file.read_text(encoding="utf-8").split() if args.tokens_file else []
    )
    expected = args.students * args.minutes
    if args.tokens_file and (
        len(supplied) != expected or len(set(supplied)) != expected
    ):
        raise ValueError(f"Token file must contain {expected} distinct tokens")

    loop = asyncio.get_running_loop()
    used_tokens: set[str] = set()
    async with (
        httpx.AsyncClient(
            limits=httpx.Limits(
                max_connections=expected, max_keepalive_connections=args.students
            )
        ) as client,
        asyncio.TaskGroup() as tasks,
    ):
        turns: list[asyncio.Task[Turn]] = []
        started = loop.time()
        for index in range(args.minutes):
            scheduled = started + INTERVAL_S * index
            if args.mint_command:
                await asyncio.sleep(max(0, scheduled - MINT_TIMEOUT_S - loop.time()))
                tokens = await mint_tokens(
                    args.mint_command, args.students, args.cmid, index + 1
                )
                if index == 0:
                    started = scheduled = loop.time()
            else:
                offset = index * args.students
                tokens = supplied[offset : offset + args.students]
            if len(set(tokens)) != args.students or used_tokens.intersection(tokens):
                raise ValueError("Each chat turn requires a fresh token")
            used_tokens.update(tokens)
            await asyncio.sleep(max(0, scheduled - loop.time()))
            for token, session in zip(tokens, sessions, strict=True):
                turns.append(
                    tasks.create_task(
                        chat_turn(
                            client,
                            args.url,
                            token,
                            session,
                            args.cmid,
                            rng.choice(questions),
                            args.timeout_s,
                        )
                    )
                )
    return {
        "students": args.students,
        "minutes": args.minutes,
        **summarize([task.result() for task in turns]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url", required=True, help="Full chat URL including /tutor/chat"
    )
    parser.add_argument(
        "--cmid", required=True, type=int, help="Moodle Book activity ID"
    )
    parser.add_argument("--students", type=int, default=45)
    parser.add_argument("--minutes", type=int, default=10)
    parser.add_argument("--timeout-s", type=float, default=90)
    parser.add_argument("--seed", type=int, default=77)
    parser.add_argument("--output", type=Path, required=True, help="JSON report path")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--tokens-file",
        type=Path,
        help="Whitespace-separated JWTs in minute/student order",
    )
    source.add_argument(
        "--mint-command",
        help="Shell command printing one fresh JWT per student per minute",
    )
    args = parser.parse_args()
    if min(
        args.cmid, args.students, args.minutes, args.timeout_s
    ) <= 0 or not math.isfinite(args.timeout_s):
        parser.error(
            "cmid, students, minutes and timeout-s must be finite and positive"
        )
    try:
        try:
            report = asyncio.run(run_load(args))
        except* ValueError as exc:
            raise ValueError(str(exc.exceptions[0])) from None
        output = json.dumps(report, indent=2) + "\n"
        args.output.write_text(output, encoding="utf-8")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(output, end="")


if __name__ == "__main__":
    main()
