import json
from hashlib import sha256
from pathlib import Path

import pymupdf
import pytest
from typer.testing import CliRunner

from lms.content import cli, figures
from lms.content.books import load_book
from lms.content.manifest import Manifest, ManifestPage, read_manifest, write_manifest
from lms.content.pages import book_manifest_path

IMAGE_WIDTH = 200
IMAGE_HEIGHT = 100
INNER_BOX = [0.25, 0.25, 0.75, 0.75]


def _block(number, bbox, *, page=1, kind="figure"):
    return {
        "id": f"p{page:04}-b{number:02}",
        "kind": kind,
        "heading_level": None,
        "label": None,
        "text_md": "Synthetic figure description",
        "alt_text": None,
        "bbox": bbox,
        "confidence": "high",
    }


def _write_ocr(work, number, blocks, **updates):
    payload = {
        "page_no": number,
        "page_type": "content",
        "printed_page_label": None,
        "continues_from_previous": False,
        "notes": None,
        "blocks": blocks,
        "source_sha256": "a" * 64,
        "prompt_sha": "b" * 64,
        "schema_sha": "c" * 64,
        **updates,
    }
    path = work / "ocr" / f"p{number:04}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@pytest.fixture
def checkpoint(data_root, catalog_entry):
    book = load_book(data_root, catalog_entry["book_id"])
    path = book_manifest_path(data_root, book.book_id)
    work = path.parent
    (work / "ocr").mkdir(parents=True)
    (work / "pages").mkdir()
    samples = bytes(
        channel
        for row in range(IMAGE_HEIGHT)
        for column in range(IMAGE_WIDTH)
        for channel in (column, row, (column + row) % 256)
    )
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, IMAGE_WIDTH, IMAGE_HEIGHT, samples, False)
    pixmap.set_dpi(300, 300)
    image = pixmap.tobytes("png")
    manifest = Manifest(book_id=book.book_id, page_count=3)
    for number in range(1, 4):
        relative_path = f"pages/p{number:04}.png"
        (work / relative_path).write_bytes(image)
        manifest.pages.append(
            ManifestPage(
                page_no=number,
                file=relative_path,
                sha256=sha256(image).hexdigest(),
                llm_sha256="a" * 64,
                width=IMAGE_WIDTH,
                height=IMAGE_HEIGHT,
                steps={"ocr": "done" if number < 3 else "pending"},
            )
        )
    write_manifest(path, manifest)
    _write_ocr(work, 1, [_block(1, INNER_BOX)])
    _write_ocr(work, 2, [])
    return book, data_root, path, pixmap


def _sidecar(work, number=1):
    return json.loads((work / "ocr" / f"p{number:04}.assets.json").read_bytes())


def test_crop_pixels_padding_and_clamping(checkpoint):
    book, _, path, original = checkpoint
    work = path.parent
    blocks = [
        _block(1, INNER_BOX),
        _block(2, [0.001, 0.001, 0.999, 0.999]),
        _block(3, None),
        _block(4, INNER_BOX, kind="paragraph"),
    ]
    ocr_path = _write_ocr(work, 1, blocks)
    ocr_bytes = ocr_path.read_bytes()

    result = CliRunner().invoke(cli.app, ["figures", "--book", book.book_id])

    assert result.exit_code == 0, result.exception
    assert "hoàn tất 2, chờ 1, lỗi 0" in result.stdout
    assert ocr_path.read_bytes() == ocr_bytes
    sidecar = _sidecar(work)
    assert sidecar["source_sha256"] == sha256(ocr_bytes).hexdigest()
    assert sidecar["issues"] == []
    assert [asset["block_id"] for asset in sidecar["figures"]] == [
        "p0001-b01",
        "p0001-b02",
    ]
    for asset, (left, top, right, bottom) in zip(
        sidecar["figures"],
        [(48, 24, 152, 76), (0, 0, IMAGE_WIDTH, IMAGE_HEIGHT)],
        strict=True,
    ):
        assert asset["asset"] == f"figures/{asset['block_id']}.png"
        contents = (work / asset["asset"]).read_bytes()
        assert asset["sha256"] == sha256(contents).hexdigest()
        assert asset["bbox_used"] == [
            left / IMAGE_WIDTH,
            top / IMAGE_HEIGHT,
            right / IMAGE_WIDTH,
            bottom / IMAGE_HEIGHT,
        ]
        crop = pymupdf.Pixmap(contents)
        assert (crop.width, crop.height) == (right - left, bottom - top)
        assert (crop.xres, crop.yres) == (300, 300)
        samples = original.samples
        assert crop.samples == b"".join(
            samples[(row * IMAGE_WIDTH + left) * 3 : (row * IMAGE_WIDTH + right) * 3]
            for row in range(top, bottom)
        )
    assert _sidecar(work, 2)["figures"] == []
    assert not (work / "ocr/p0003.assets.json").exists()


def test_bad_bboxes_are_reported_without_failing_page(checkpoint):
    book, data_root, path, _ = checkpoint
    work = path.parent
    boxes = [
        [-0.01, 0, 0.5, 1],
        [0, 0, 0.05, 0.05],
        [0, 0, 0.8, 0.05],
        [0.5, 0, 0.25, 1],
        [0, 0, 1],
        ["bad", 0, 1, 1],
        INNER_BOX,
    ]
    _write_ocr(work, 1, [_block(number, bbox) for number, bbox in enumerate(boxes, 1)])

    assert figures.run_figures(book, data_root)[0].steps["figures"] == "done"

    sidecar = _sidecar(work)
    assert [(issue["block_id"], issue["code"]) for issue in sidecar["issues"]] == [
        ("p0001-b01", "bbox_out_of_bounds"),
        ("p0001-b02", "bbox_too_small"),
        ("p0001-b03", "bbox_aspect_ratio"),
        ("p0001-b04", "invalid_bbox"),
        ("p0001-b05", "invalid_bbox"),
        ("p0001-b06", "invalid_bbox"),
    ]
    assert all(issue["message"] for issue in sidecar["issues"])
    assert [asset["block_id"] for asset in sidecar["figures"]] == [
        "p0001-b02",
        "p0001-b03",
        "p0001-b07",
    ]


def test_resume_skips_cached_pages_and_identical_pngs(checkpoint, monkeypatch):
    book, data_root, path, _ = checkpoint
    work = path.parent
    figures.run_figures(book, data_root)
    png_path = work / "figures/p0001-b01.png"
    sidecar_path = work / "ocr/p0001.assets.json"
    initial_digest = sha256(png_path.read_bytes()).hexdigest()
    writes = []
    write_atomic = figures.write_atomic

    def track_write(destination: Path, contents: bytes):
        writes.append(destination)
        write_atomic(destination, contents)

    monkeypatch.setattr(figures, "write_atomic", track_write)
    with monkeypatch.context() as patch:

        def unexpected_crop(*args, **kwargs):
            pytest.fail("An unchanged OCR artifact must not be cropped again")

        patch.setattr(pymupdf, "Pixmap", unexpected_crop)
        figures.run_figures(book, data_root)
    assert writes == []

    ocr_path = _write_ocr(
        work, 1, [_block(1, INNER_BOX)], notes="Only metadata changed"
    )
    figures.run_figures(book, data_root)
    assert writes == [sidecar_path]
    assert _sidecar(work)["source_sha256"] == sha256(ocr_path.read_bytes()).hexdigest()
    assert sha256(png_path.read_bytes()).hexdigest() == initial_digest

    writes.clear()
    _write_ocr(work, 1, [_block(1, [0, 0, 0.5, 0.5])])
    figures.run_figures(book, data_root)
    assert writes == [png_path, sidecar_path]
    assert sha256(png_path.read_bytes()).hexdigest() != initial_digest


def test_publish_failure_resumes_without_rewriting_assets(checkpoint, monkeypatch):
    book, data_root, path, _ = checkpoint
    work = path.parent
    sidecar_path = work / "ocr/p0001.assets.json"
    original_replace = Path.replace

    def interrupt_sidecar(self, target):
        if target == sidecar_path:
            raise PermissionError("Synthetic sidecar publish failure")
        return original_replace(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", interrupt_sidecar)
        pages = figures.run_figures(book, data_root)
    assert [page.steps["figures"] for page in pages] == ["failed", "done", "pending"]
    assert not sidecar_path.exists()
    assert list(sidecar_path.parent.glob(".p0001.assets.json.*.tmp")) == []
    asset = work / "figures/p0001-b01.png"
    contents = asset.read_bytes()
    written_at = asset.stat().st_mtime_ns

    assert figures.run_figures(book, data_root)[0].steps["figures"] == "done"
    assert _sidecar(work)["figures"][0]["sha256"] == sha256(contents).hexdigest()
    assert asset.stat().st_mtime_ns == written_at


@pytest.mark.parametrize(
    "problem", ["hash", "image", "ocr", "missing", "stale", "page"]
)
def test_page_failures_are_isolated_and_resumable(checkpoint, problem):
    book, data_root, path, _ = checkpoint
    work = path.parent
    image = work / "pages/p0001.png"
    ocr = work / "ocr/p0001.json"
    image_bytes, ocr_bytes = image.read_bytes(), ocr.read_bytes()
    if problem in {"hash", "image"}:
        image.write_bytes(b"not a PNG")
        if problem == "image":
            manifest = read_manifest(path, book.book_id)
            manifest.pages[0].sha256 = sha256(image.read_bytes()).hexdigest()
            write_manifest(path, manifest)
    elif problem == "ocr":
        ocr.write_bytes(b"not JSON")
    elif problem == "missing":
        ocr.unlink()
    elif problem == "stale":
        _write_ocr(work, 1, [_block(1, INNER_BOX)], source_sha256="f" * 64)
    else:
        _write_ocr(work, 1, [_block(1, INNER_BOX, page=4)], page_no=4)

    result = CliRunner().invoke(cli.app, ["figures", "--book", book.book_id])

    assert result.exit_code == 1, result.exception
    assert "hoàn tất 1, chờ 1, lỗi 1" in result.stdout
    manifest = read_manifest(path, book.book_id)
    assert [page.steps["figures"] for page in manifest.pages] == [
        "failed",
        "done",
        "pending",
    ]
    assert manifest.pages[0].steps["ocr"] == "done"
    assert not (work / "ocr/p0001.assets.json").exists()

    image.write_bytes(image_bytes)
    ocr.write_bytes(ocr_bytes)
    manifest.pages[0].sha256 = sha256(image_bytes).hexdigest()
    write_manifest(path, manifest)
    assert figures.run_figures(book, data_root)[0].steps["figures"] == "done"


def test_missing_manifest_reports_prerequisite(data_root, catalog_entry):
    result = CliRunner().invoke(
        cli.app, ["figures", "--book", catalog_entry["book_id"]]
    )
    assert result.exit_code == 1
    assert "Chạy lms-content pages" in result.stderr
