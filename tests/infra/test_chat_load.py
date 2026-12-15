import argparse

import httpx
import pytest

from infra.loadtest import chat_load


@pytest.mark.parametrize(
    ("status", "stream", "empty", "error"),
    [
        (
            200,
            ': ping\n\nevent: delta\ndata: "Phân số"\n\nevent: done\ndata: {}\n\n',
            False,
            None,
        ),
        (200, 'event: delta\ndata: " "\n\nevent: done\ndata: {}\n\n', True, None),
        (200, 'event: delta\ndata: "Một phần"\n\n', False, "incomplete_stream"),
        (200, "event: error\ndata: {}\n\n", True, "sse_error"),
        (200, "event: delta\ndata: {}\n\n", True, "invalid_stream"),
        (503, "", True, "http_503"),
    ],
)
@pytest.mark.asyncio
async def test_chat_turn_counts_sse_outcomes(status, stream, empty, error):
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-token"
        return httpx.Response(status, text=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await chat_load.chat_turn(
            client,
            "https://test.invalid/tutor/chat",
            "test-token",
            "session",
            1,
            "Phân số?",
            1,
        )
    assert result.empty is empty and result.error == error


@pytest.mark.asyncio
@pytest.mark.parametrize("mint_command", ["mint", None])
async def test_run_load_uses_fresh_tokens_for_each_wave(
    monkeypatch, tmp_path, mint_command
):
    minted = []
    calls = []

    async def mint(command, students, cmid, minute):
        minted.append((command, students, cmid, minute))
        return [f"token-{minute}-{i}" for i in range(students)]

    async def chat(client, url, token, session, cmid, question, timeout_s):
        calls.append((token, session, question))
        return chat_load.Turn(0.05, False, None)

    monkeypatch.setattr(chat_load, "mint_tokens", mint)
    monkeypatch.setattr(chat_load, "chat_turn", chat)
    monkeypatch.setattr(chat_load, "INTERVAL_S", 0)
    tokens_file = None
    if mint_command is None:
        tokens_file = tmp_path / "tokens.txt"
        tokens_file.write_text(
            "token-1-0 token-1-1\ntoken-2-0 token-2-1", encoding="utf-8"
        )
    report = await chat_load.run_load(
        argparse.Namespace(
            seed=77,
            students=2,
            minutes=2,
            cmid=1,
            url="https://test.invalid",
            timeout_s=90,
            tokens_file=tokens_file,
            mint_command=mint_command,
        )
    )
    assert minted == ([("mint", 2, 1, 1), ("mint", 2, 1, 2)] if mint_command else [])
    assert [token for token, _, _ in calls] == [
        "token-1-0",
        "token-1-1",
        "token-2-0",
        "token-2-1",
    ]
    assert [session for _, session, _ in calls[:2]] == [
        session for _, session, _ in calls[2:]
    ]
    assert len({token for token, _, _ in calls}) == report["requests"] == 4
    assert report["p95_s"] == 0.05 and report["errors"] == report["empty_turns"] == 0


def test_summarize_counts_errors_and_uses_nearest_rank():
    turns = [chat_load.Turn(seconds, False, None) for seconds in range(1, 20)]
    turns.append(chat_load.Turn(100, True, "http_503"))
    result = chat_load.summarize(turns)
    assert result["p50_s"] == 10 and result["p95_s"] == 19 and result["max_s"] == 100
    assert result["errors"] == result["http_5xx"] == result["empty_turns"] == 1
    assert result["error_rate"] == 0.05
