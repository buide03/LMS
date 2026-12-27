"""Transcribe rendered page images and checkpoint batch progress."""

import json
import re
from base64 import b64encode
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from functools import partial
from hashlib import sha1, sha256
from importlib.resources import files
from math import isfinite
from pathlib import Path
from time import monotonic, sleep

from pydantic import ValidationError
from sqlalchemy import func, select

from lms.content.books import BookConfig
from lms.content.manifest import (
    Digest,
    Manifest,
    ManifestPage,
    OCRBatch,
    OCRBatchPage,
    read_manifest,
    write_atomic,
    write_manifest,
)
from lms.content.pages import _lock_book, book_manifest_path
from lms.content.schemas import PageBlocks
from lms.content.telemetry import BatchMetrics, cache_hit, content_batch
from lms.core import llm
from lms.core.db import get_session
from lms.core.models import LLMUsage

TASK = "ocr"
DEFAULT_BATCH_TIMEOUT = 86_400
DEFAULT_POLL_INTERVAL = 30


class OCRError(Exception):
    """OCR could not proceed or could not be completed in this invocation."""


class OCRArtifact(PageBlocks):
    source_sha256: Digest
    prompt_sha: Digest
    schema_sha: Digest


@dataclass(frozen=True)
class OCRVersion:
    prompt_sha: str
    schema_sha: str

    def metadata(self, source_sha256: str) -> dict[str, str]:
        return {
            "source_sha256": source_sha256,
            "prompt_sha": self.prompt_sha,
            "schema_sha": self.schema_sha,
        }


def ocr_cost(book_id: str) -> Decimal:
    statement = select(func.coalesce(func.sum(LLMUsage.cost_usd_est), 0)).where(
        LLMUsage.task == TASK, LLMUsage.ref.startswith(f"{book_id}:", autoescape=True)
    )
    with get_session() as session:
        return session.execute(statement).scalar_one()


def _selected_pages(
    manifest: Manifest, book: BookConfig, selection: str | None, retry_failed: bool
) -> list[ManifestPage]:
    ready = {page.page_no: page for page in manifest.current_pages()}
    if selection is None:
        numbers = ready.keys() - set(book.skip_pages)
        if retry_failed:
            numbers = ready.keys()
    else:
        numbers = set()
        for item in selection.split(","):
            if not (
                match := re.fullmatch(r"([0-9]+)(?:\s*-\s*([0-9]+))?", item.strip())
            ):
                raise OCRError("Danh sách trang không hợp lệ; ví dụ: 1-20,25.")
            first = int(match[1])
            last = int(match[2]) if match[2] else first
            if not 1 <= first <= last <= manifest.page_count:
                raise OCRError(f"Khoảng trang phải nằm trong 1–{manifest.page_count}.")
            numbers.update(range(first, last + 1))
        if missing := numbers - ready.keys():
            raise OCRError(f"Trang {min(missing)} chưa được tách cho bản PDF hiện tại.")
    return [ready[number] for number in sorted(numbers)]


def _image(work_dir: Path, page: ManifestPage) -> tuple[bytes, str]:
    path = work_dir / "pages" / f"p{page.page_no:04}.llm.png"
    try:
        contents = path.read_bytes()
    except OSError as exc:
        raise OCRError("Không đọc được ảnh OCR; chạy lại lms-content pages.") from exc
    digest = sha256(contents).hexdigest()
    if digest != page.llm_sha256:
        raise OCRError("Hash ảnh OCR không khớp manifest; chạy lại lms-content pages.")
    return contents, digest


def _paths(work_dir: Path, page_no: int, metadata: dict[str, str]) -> tuple[Path, Path]:
    name = f"p{page_no:04}.json"
    key = sha256(":".join(metadata.values()).encode("ascii")).hexdigest()
    root = work_dir / "ocr"
    return root / name, root / "cache" / key / name


def _restore_cache(work_dir: Path, page_no: int, metadata: dict[str, str]) -> bool:
    output, cache = _paths(work_dir, page_no, metadata)
    for path in (output, cache):
        try:
            contents = path.read_bytes()
            artifact = OCRArtifact.model_validate_json(contents)
        except (FileNotFoundError, ValidationError):
            continue
        if artifact.page_no == page_no and all(
            getattr(artifact, name) == digest for name, digest in metadata.items()
        ):
            if path == cache:
                write_atomic(output, contents)
            return True
    return False


def _record(
    work_dir: Path,
    page: ManifestPage,
    metadata: dict[str, str],
    transcribe: Callable[[], PageBlocks],
) -> None:
    try:
        result = transcribe()
        if result.page_no != page.page_no:
            raise OCRError("Kết quả OCR không khớp số trang PDF.")
    except (llm.LLMError, ValidationError) as exc:
        reason = type(exc).__name__
        if isinstance(exc, llm.LLMBatchItemNotCompleted):
            reason = f"{reason}: {exc.status}"
        _set_status(page, "OCR thất bại: " + reason)
        return
    except OCRError as exc:
        _set_status(page, str(exc))
        return

    artifact = OCRArtifact(**result.model_dump(), **metadata)
    output, cache = _paths(work_dir, page.page_no, metadata)
    contents = (artifact.model_dump_json(indent=2) + "\n").encode("utf-8")
    write_atomic(cache, contents)
    write_atomic(output, contents)
    _set_status(page, None)


def _set_status(page: ManifestPage, error: str | None) -> None:
    page.steps[TASK] = "failed" if error else "done"
    page.error = error


def _poll_batch(
    batch_id: str, timeout: float, interval: float
) -> dict[str, llm.BatchItemResult]:
    deadline = monotonic() + timeout
    while True:
        try:
            return llm.batch_results(batch_id)
        except llm.LLMBatchPending:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise OCRError(
                    f"Hết thời gian chờ batch {batch_id}; chạy lại lệnh ocr để tiếp tục."
                ) from None
            sleep(min(interval, remaining))


def _finish_batch(
    path: Path,
    manifest: Manifest,
    batch: OCRBatch,
    timeout: float,
    interval: float,
    metrics: BatchMetrics,
) -> list[ManifestPage]:
    recorded = []
    ready = {page.page_no: page for page in manifest.current_pages()}
    if not batch.results_saved:
        results = _poll_batch(batch.batch_id, timeout, interval)
        if results.keys() != {item.custom_id for item in batch.pages}:
            raise OCRError(
                f"Danh sách kết quả batch {batch.batch_id} không khớp manifest."
            )
        version = OCRVersion(batch.prompt_sha, batch.schema_sha)
        for item in batch.pages:
            page = ready.get(item.page_no)
            if page is None or page.llm_sha256 != item.source_sha256:
                result = results[item.custom_id]
                metrics.record(ok=result.status == "succeeded" and result.error is None)
                continue
            _record(
                path.parent,
                page,
                version.metadata(item.source_sha256),
                partial(llm.parse_batch_result, results[item.custom_id], PageBlocks),
            )
            recorded.append(page)
            metrics.record(ok=page.steps[TASK] == "done")
        batch.results_saved = True
        write_manifest(path, manifest)
    else:
        metrics.skipped_cached = len(batch.pages)
        recorded = [
            page
            for item in batch.pages
            if (page := ready.get(item.page_no)) is not None
        ]
    llm.batch_cleanup(batch.batch_id)
    manifest.batch = None
    write_manifest(path, manifest)
    return recorded


def run_ocr(
    book: BookConfig,
    data_dir: Path,
    *,
    selection: str | None = None,
    sync: bool = False,
    retry_failed: bool = False,
    force: bool = False,
    timeout: float = DEFAULT_BATCH_TIMEOUT,
    interval: float = DEFAULT_POLL_INTERVAL,
) -> list[ManifestPage]:
    if not all(isfinite(value) and value > 0 for value in (timeout, interval)):
        raise OCRError(
            "Thời gian chờ và chu kỳ kiểm tra batch phải là số dương hữu hạn."
        )
    path = book_manifest_path(data_dir, book.book_id)
    with _lock_book(path.parent):
        manifest = read_manifest(path, book.book_id)
        if manifest is None:
            raise OCRError(f"Chạy lms-content pages --book {book.book_id} trước.")
        if manifest.batch is not None:
            batch = manifest.batch
            with content_batch(
                len(batch.pages), len({item.custom_id for item in batch.pages})
            ) as metrics:
                return _finish_batch(path, manifest, batch, timeout, interval, metrics)

        selected = _selected_pages(manifest, book, selection, retry_failed)
        prompt = files("lms.content").joinpath("prompts", "ocr_vi.md").read_bytes()
        if book.kind != "textbook":
            variant = files("lms.content").joinpath("prompts", f"ocr_{book.kind}_vi.md")
            prompt += b"\n" + variant.read_bytes()
        system = prompt.decode("utf-8")
        schema = json.dumps(PageBlocks.model_json_schema(), sort_keys=True)
        version = OCRVersion(
            sha256(prompt).hexdigest(), sha256(schema.encode()).hexdigest()
        )
        requests = []
        batch_pages = []
        skipped_cached = 0
        for page in selected:
            failed = page.steps.get(TASK) == "failed"
            if (retry_failed and not failed) or (
                failed and not (retry_failed or force)
            ):
                continue
            try:
                image, digest = _image(path.parent, page)
            except OCRError as exc:
                _set_status(page, str(exc))
                write_manifest(path, manifest)
                continue
            metadata = version.metadata(digest)
            if not (force or retry_failed) and _restore_cache(
                path.parent, page.page_no, metadata
            ):
                cache_hit()
                skipped_cached += 1
                if page.steps.get(TASK) != "done" or page.error is not None:
                    _set_status(page, None)
                    write_manifest(path, manifest)
                continue
            ref = f"{book.book_id}:p{page.page_no:04}:{digest[:12]}"
            messages = [
                llm.Message(
                    "user",
                    [
                        llm.TextPart(f"Số trang PDF: {page.page_no}"),
                        llm.ImagePart("image/png", b64encode(image).decode("ascii")),
                    ],
                )
            ]
            if sync or retry_failed:
                _record(
                    path.parent,
                    page,
                    metadata,
                    partial(
                        llm.parse,
                        TASK,
                        system=system,
                        messages=messages,
                        output_model=PageBlocks,
                        ref=ref,
                    ),
                )
                write_manifest(path, manifest)
                continue
            custom_id = (
                f"{TASK}_{sha1(ref.encode(), usedforsecurity=False).hexdigest()[:16]}"
            )
            requests.append(
                llm.BatchRequest(
                    custom_id=custom_id,
                    system=system,
                    messages=messages,
                    output_model=PageBlocks,
                    ref=ref,
                )
            )
            batch_pages.append(
                OCRBatchPage(
                    page_no=page.page_no, custom_id=custom_id, source_sha256=digest
                )
            )

        if requests:
            with content_batch(
                len(requests),
                len({item.custom_id for item in requests}),
                skipped_cached=skipped_cached,
            ) as metrics:
                batch = OCRBatch(
                    batch_id=llm.batch_submit(TASK, requests),
                    pages=batch_pages,
                    prompt_sha=version.prompt_sha,
                    schema_sha=version.schema_sha,
                )
                manifest.batch = batch
                write_manifest(path, manifest)
                _finish_batch(path, manifest, batch, timeout, interval, metrics)
        return selected
