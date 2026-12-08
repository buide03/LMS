"""Extract figure assets from rendered textbook pages without changing OCR output."""

import logging
from hashlib import sha256
from math import ceil, floor
from pathlib import Path
from typing import Any

import pymupdf
from pydantic import (
    BaseModel,
    ValidationError,
    ValidationInfo,
    ValidatorFunctionWrapHandler,
    field_validator,
)

from lms.content.books import BookConfig
from lms.content.manifest import (
    Digest,
    ManifestPage,
    StepStatus,
    read_manifest,
    write_atomic,
    write_manifest,
)
from lms.content.ocr import OCRArtifact
from lms.content.pages import _lock_book, book_manifest_path
from lms.content.schemas import Block

_logger = logging.getLogger(__name__)


class FigureError(Exception):
    """Figure extraction could not proceed for the requested input."""


class _FigureBlock(Block):
    @field_validator("bbox", mode="wrap")
    @classmethod
    def check_bbox(
        cls, value: Any, handler: ValidatorFunctionWrapHandler, info: ValidationInfo
    ) -> list[float] | None:
        """Defer figure box geometry to B3 and mark malformed boxes as empty."""
        if info.data.get("kind") != "figure":
            return Block.check_bbox(handler(value))
        try:
            return handler(value)
        except ValidationError:
            return []


class _FigureOCRArtifact(OCRArtifact):
    blocks: list[_FigureBlock]


class _FigureAsset(BaseModel):
    block_id: str
    asset: str
    bbox_used: tuple[float, float, float, float]
    sha256: Digest


class _FigureIssue(BaseModel):
    block_id: str
    code: str
    message: str


class _Sidecar(BaseModel):
    source_sha256: Digest
    figures: list[_FigureAsset]
    issues: list[_FigureIssue]


def _add_figure(
    work_dir: Path, image: pymupdf.Pixmap, block: _FigureBlock, sidecar: _Sidecar
) -> None:
    bbox = block.bbox
    if bbox is None:
        return

    def issue(code: str, message: str) -> None:
        sidecar.issues.append(
            _FigureIssue(block_id=block.id, code=code, message=message)
        )

    if len(bbox) != 4:
        issue("invalid_bbox", "Bounding box phải có bốn tọa độ số.")
        return
    if not all(0 <= coordinate <= 1 for coordinate in bbox):
        issue("bbox_out_of_bounds", "Tọa độ bounding box phải nằm trong [0, 1].")
        return

    left, top, right, bottom = bbox
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        issue("invalid_bbox", "Chiều rộng và chiều cao bounding box phải dương.")
        return
    if width * height < 0.005:
        issue("bbox_too_small", "Diện tích bounding box nhỏ hơn 0,5% diện tích trang.")
    pixel_width, pixel_height = width * image.width, height * image.height
    if max(pixel_width, pixel_height) > 20 * min(pixel_width, pixel_height):
        issue("bbox_aspect_ratio", "Tỉ lệ cạnh dài trên cạnh ngắn vượt quá 20.")

    margin_x, margin_y = pixel_width * 0.02, pixel_height * 0.02
    rect = pymupdf.IRect(
        max(0, floor(left * image.width - margin_x)),
        max(0, floor(top * image.height - margin_y)),
        min(image.width, ceil(right * image.width + margin_x)),
        min(image.height, ceil(bottom * image.height + margin_y)),
    )
    crop = pymupdf.Pixmap(image.colorspace, rect, image.alpha)
    crop.copy(image, rect)
    crop.set_dpi(image.xres, image.yres)
    contents = crop.tobytes("png")
    digest = sha256(contents).hexdigest()
    asset = Path("figures") / f"{block.id}.png"
    destination = work_dir / asset
    try:
        existing_digest = sha256(destination.read_bytes()).hexdigest()
    except FileNotFoundError:
        existing_digest = None
    if existing_digest != digest:
        write_atomic(destination, contents)

    sidecar.figures.append(
        _FigureAsset(
            block_id=block.id,
            asset=asset.as_posix(),
            bbox_used=(
                rect.x0 / image.width,
                rect.y0 / image.height,
                rect.x1 / image.width,
                rect.y1 / image.height,
            ),
            sha256=digest,
        )
    )


def _extract_page(work_dir: Path, page: ManifestPage) -> StepStatus:
    name = f"p{page.page_no:04}"
    ocr_path = work_dir / "ocr" / f"{name}.json"
    try:
        contents = ocr_path.read_bytes()
    except FileNotFoundError:
        if page.steps.get("ocr") == "done":
            raise FigureError(f"Không tìm thấy kết quả OCR: {ocr_path.name}.") from None
        return "pending"

    artifact = _FigureOCRArtifact.model_validate_json(contents)
    if artifact.page_no != page.page_no:
        raise FigureError("Kết quả OCR không khớp số trang PDF.")
    if page.llm_sha256 is not None and artifact.source_sha256 != page.llm_sha256:
        raise FigureError("Kết quả OCR không khớp ảnh OCR trong manifest.")

    digest = sha256(contents).hexdigest()
    sidecar_path = ocr_path.with_suffix(".assets.json")
    try:
        cached = _Sidecar.model_validate_json(sidecar_path.read_bytes())
    except (FileNotFoundError, ValidationError):
        cached = None
    if cached is not None and cached.source_sha256 == digest:
        return "done"

    image_bytes = (work_dir / "pages" / f"{name}.png").read_bytes()
    if sha256(image_bytes).hexdigest() != page.sha256:
        raise FigureError(
            "Hash ảnh trang không khớp manifest; chạy lại lms-content pages."
        )
    sidecar = _Sidecar(source_sha256=digest, figures=[], issues=[])
    if blocks := [block for block in artifact.blocks if block.kind == "figure"]:
        image = pymupdf.Pixmap(image_bytes)
        for block in blocks:
            _add_figure(work_dir, image, block, sidecar)
    write_atomic(
        sidecar_path, (sidecar.model_dump_json(indent=2) + "\n").encode("utf-8")
    )
    return "done"


def run_figures(book: BookConfig, data_dir: Path) -> list[ManifestPage]:
    """Extract figures from current pages and checkpoint each page independently."""
    path = book_manifest_path(data_dir, book.book_id)
    with _lock_book(path.parent):
        manifest = read_manifest(path, book.book_id)
        if manifest is None:
            raise FigureError(f"Chạy lms-content pages --book {book.book_id} trước.")
        current = manifest.current_pages()
        for page in current:
            try:
                status = _extract_page(path.parent, page)
            except FigureError as exc:
                _logger.warning("Trang %s: %s", page.page_no, exc)
                status = "failed"
            except ValidationError:
                _logger.warning("Trang %s: JSON OCR không hợp lệ.", page.page_no)
                status = "failed"
            except (
                OSError,
                ValueError,
                RuntimeError,
                pymupdf.mupdf.FzErrorBase,
            ) as exc:
                _logger.warning(
                    "Trang %s: Không thể xử lý ảnh hoặc tệp (%s).",
                    page.page_no,
                    type(exc).__name__,
                )
                status = "failed"
            if page.steps.get("figures") != status:
                page.steps["figures"] = status
                write_manifest(path, manifest)
        return current
