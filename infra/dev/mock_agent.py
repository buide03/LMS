"""Serve synthetic Tutor SSE replies on a local development machine."""

import asyncio
import json
import os
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, PositiveInt

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["POST"],
    allow_headers=["Authorization", "Content-Type"],
)
bearer = HTTPBearer(auto_error=False)


class ChatRequest(BaseModel):
    cmid: PositiveInt


async def reply_fragments(book_cmid: int) -> AsyncIterator[str]:
    """Yield visibly separated chunks, including markup split across events."""
    fragments = [
        "**Cùng ôn lại",
        " công thức nhé!**\n\n- Bình phương: $x",
        "^2 = x \\times x$.\n- Ví dụ:\n",
        "$$\\frac{6}{2} = 3$$\n",
        f"[Xem mục ví dụ](lesson:{book_cmid}#tutor-demo)",
    ]
    for index, fragment in enumerate(fragments):
        if index:
            await asyncio.sleep(0.35)
        yield f"data: {json.dumps(fragment, ensure_ascii=False)}\n\n"
    yield "event: done\ndata: {}\n\n"


@app.post("/tutor/chat")
async def chat(
    request: ChatRequest,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> StreamingResponse:
    """Check for a Bearer header and stream a synthetic lesson reference."""
    if not credentials:
        raise HTTPException(
            status_code=401,
            detail="Cần mã truy cập Trợ giảng AI.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    book_cmid = int(os.getenv("MOCK_BOOK_CMID") or request.cmid)
    return StreamingResponse(
        reply_fragments(book_cmid),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
