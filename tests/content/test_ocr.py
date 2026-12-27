import json
from base64 import b64decode
from decimal import Decimal
from hashlib import sha1, sha256
from unittest.mock import Mock

import pymupdf
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from lms.content import cli, ocr
from lms.content.books import load_book
from lms.content.manifest import Manifest, ManifestPage, read_manifest, write_manifest
from lms.content.pages import book_manifest_path
from lms.content.schemas import Block, PageBlocks
from lms.core import llm


def page_payload(number):
    return {
        "page_no": number,
        "page_type": "content",
        "printed_page_label": None,
        "continues_from_previous": False,
        "notes": None,
        "blocks": [
            {
                "id": f"p{number:04}-b01",
                "kind": "paragraph",
                "heading_level": None,
                "label": None,
                "text_md": f"Trang thử {number}",
                "alt_text": None,
                "bbox": [0, 0.1, 1, 0.9],
                "confidence": "high",
            }
        ],
    }


@pytest.fixture
def checkpoint(data_root, catalog_entry):
    book_id = catalog_entry["book_id"]
    path = book_manifest_path(data_root, book_id)
    directory = path.parent / "pages"
    directory.mkdir(parents=True)
    pages = []
    for number in range(1, 4):
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 2, 2), False)
        pixmap.clear_with(number)
        image = pixmap.tobytes("png")
        (directory / f"p{number:04}.llm.png").write_bytes(image)
        pages.append(
            ManifestPage(
                page_no=number,
                file=f"pages/p{number:04}.png",
                width=2,
                height=2,
                sha256="0" * 64,
                llm_sha256=sha256(image).hexdigest(),
            )
        )
    write_manifest(path, Manifest(book_id=book_id, page_count=3, pages=pages))
    return path


@pytest.fixture
def api(monkeypatch):
    api = Mock(
        spec=[
            "parse",
            "batch_submit",
            "batch_results",
            "parse_batch_result",
            "batch_cleanup",
        ]
    )
    for name in (
        "parse",
        "batch_submit",
        "batch_results",
        "parse_batch_result",
        "batch_cleanup",
    ):
        monkeypatch.setattr(llm, name, getattr(api, name))
    api.batch_submit.return_value = "batch_test"
    return api


def run(path, *arguments):
    return CliRunner().invoke(cli.app, ["ocr", "--book", path.parent.name, *arguments])


def manifest_at(path):
    return read_manifest(path, path.parent.name)


def output_at(path, number):
    return path.parent / f"ocr/p{number:04}.json"


def fake_parse(task, **kwargs):
    assert task == "ocr"
    assert kwargs["output_model"] is PageBlocks
    number = int(kwargs["ref"].split(":")[1][1:])
    return PageBlocks.model_validate(page_payload(number))


@pytest.mark.parametrize(
    ("kind", "instruction"),
    [("theory", "Kiến thức cần nhớ"), ("exercises", "CƠ BẢN, VẬN DỤNG")],
)
def test_paired_ocr_uses_image_and_document_instructions(
    checkpoint, data_root, api, kind, instruction
):
    book = load_book(data_root, checkpoint.parent.name).model_copy(
        update={
            "kind": kind,
            "pair": "synthetic-theory" if kind == "exercises" else None,
        }
    )
    api.parse.side_effect = fake_parse
    ocr.run_ocr(book, data_root, selection="1", sync=True)
    request = api.parse.call_args.kwargs
    assert instruction in request["system"]
    assert "Bài c.l." in request["system"]
    assert isinstance(request["messages"][0].parts[1], llm.ImagePart)


def test_batch_matches_shuffled_results_and_retries_only_failure(
    checkpoint, api, command_traces
):
    previous = manifest_at(checkpoint)

    def submit(task, requests):
        assert task == "ocr"
        assert len(requests) == 3
        for number, request in enumerate(requests, 1):
            page = previous.pages[number - 1]
            assert (
                request.ref == f"{previous.book_id}:p{number:04}:{page.llm_sha256[:12]}"
            )
            assert (
                request.custom_id
                == f"ocr_{sha1(request.ref.encode()).hexdigest()[:16]}"
            )
            assert request.output_model is PageBlocks
            assert "Chép nguyên văn tiếng Việt" in request.system
            image = request.messages[0].parts[1]
            assert image.media_type == "image/png"
            assert (
                b64decode(image.data_b64)
                == (checkpoint.parent / f"pages/p{number:04}.llm.png").read_bytes()
            )
        return "batch_test"

    def results(batch_id):
        batch = manifest_at(checkpoint).batch
        assert batch.batch_id == batch_id
        return {item.custom_id: item.page_no for item in reversed(batch.pages)}

    def parse_item(number, model):
        if number == 2:
            raise llm.LLMRefusal(None, "not persisted")
        return model.model_validate(page_payload(number))

    def cleanup(batch_id):
        saved = manifest_at(checkpoint)
        assert saved.batch.batch_id == batch_id
        assert saved.batch.results_saved
        assert [page.steps["ocr"] for page in saved.pages] == ["done", "failed", "done"]
        assert (
            "LLMRefusal" in saved.pages[1].error
            and "not persisted" not in saved.pages[1].error
        )
        for number in (1, 3):
            assert (
                json.loads(output_at(checkpoint, number).read_bytes())["page_no"]
                == number
            )
        assert not output_at(checkpoint, 2).exists()

    api.batch_submit.side_effect = submit
    api.batch_results.side_effect = results
    api.parse_batch_result.side_effect = parse_item
    api.batch_cleanup.side_effect = cleanup
    api.parse.side_effect = fake_parse

    result = run(checkpoint, "--pages", "1-2,3,1")
    assert result.exit_code == 0, result.exception
    trace = command_traces[-1]
    assert trace.agent == "content"
    assert trace.fields["book"] == previous.book_id and trace.fields["step"] == "ocr"
    assert trace.status == "error" and trace.error_type == "OCRError"
    step, batch = trace.spans
    assert step.name == "content.ocr" and step.attrs["batch_errors"] == 1
    assert batch.name == "content.batch" and batch.status == "error"
    assert batch.parent_span_id == step.span_id
    assert batch.attrs == {
        "requests": 3,
        "succeeded": 2,
        "errored": 1,
        "skipped_cached": 0,
        "custom_id_count": 3,
    }
    assert manifest_at(checkpoint).batch is None
    api.batch_cleanup.assert_called_once_with("batch_test")

    assert run(checkpoint).exit_code == 0
    assert command_traces[-1].trace_id != trace.trace_id
    assert [item.name for item in command_traces[-1].spans] == ["content.ocr"]
    assert command_traces[-1].spans[0].attrs["skipped_cached"] == 2
    api.batch_submit.assert_called_once()
    api.parse.assert_not_called()

    result = run(checkpoint, "--retry-failed")
    assert result.exit_code == 0, result.exception
    api.parse.assert_called_once()
    assert ":p0002:" in api.parse.call_args.kwargs["ref"]
    assert manifest_at(checkpoint).pages[1].error is None


def test_batch_resumes_after_poll_timeout(checkpoint, api, monkeypatch):
    api.batch_results.side_effect = llm.LLMBatchPending("pending")
    clock = iter([0, 0, 1])
    monkeypatch.setattr(ocr, "monotonic", lambda: next(clock))
    wait = Mock()
    monkeypatch.setattr(ocr, "sleep", wait)

    result = run(checkpoint, "--pages", "1", "--timeout", "1")
    assert result.exit_code == 1 and "Hết thời gian" in result.stderr
    wait.assert_called_once_with(1)
    saved = manifest_at(checkpoint).batch
    assert saved.batch_id == "batch_test"
    assert not saved.results_saved
    api.batch_cleanup.assert_not_called()

    monkeypatch.setattr(ocr, "monotonic", lambda: 0)
    api.batch_results.side_effect = None
    api.batch_results.return_value = {saved.pages[0].custom_id: "returned"}
    api.parse_batch_result.return_value = PageBlocks.model_validate(page_payload(1))
    result = run(checkpoint, "--pages", "1")
    assert result.exit_code == 0, result.exception
    assert manifest_at(checkpoint).batch is None
    api.batch_submit.assert_called_once()
    api.batch_cleanup.assert_called_once()


def test_batch_keeps_results_until_files_and_manifest_are_saved(
    checkpoint, api, monkeypatch
):
    api.batch_results.side_effect = lambda _: {
        manifest_at(checkpoint).batch.pages[0].custom_id: "returned"
    }
    api.parse_batch_result.return_value = PageBlocks.model_validate(page_payload(1))
    output = output_at(checkpoint, 1)
    write = ocr.write_atomic

    def interrupted(path, contents):
        if path == output:
            raise PermissionError("synthetic interruption")
        write(path, contents)

    with monkeypatch.context() as patch:
        patch.setattr(ocr, "write_atomic", interrupted)
        assert run(checkpoint, "--pages", "1").exit_code == 1
    api.batch_cleanup.assert_not_called()
    assert not manifest_at(checkpoint).batch.results_saved

    api.batch_cleanup.side_effect = llm.LLMConnectionError("test")
    assert run(checkpoint).exit_code == 1
    assert output.exists()
    assert manifest_at(checkpoint).batch.results_saved
    assert api.batch_results.call_count == 2

    api.batch_cleanup.side_effect = None
    assert run(checkpoint).exit_code == 0
    assert manifest_at(checkpoint).batch is None
    api.batch_submit.assert_called_once()
    assert api.batch_results.call_count == 2


def test_cache_versions_by_image_prompt_and_schema(
    checkpoint, api, monkeypatch, tmp_path
):
    api.parse.side_effect = fake_parse
    arguments = ("--pages", "1", "--sync")
    assert run(checkpoint, *arguments).exit_code == 0
    output = output_at(checkpoint, 1)
    original = output.read_bytes()
    cache = output.parent / "cache"
    (old_cache,) = cache.glob("*/p0001.json")

    output.unlink()
    assert run(checkpoint, *arguments).exit_code == 0
    assert output.read_bytes() == original
    api.parse.assert_called_once()

    prompt_dir = tmp_path / "prompts"
    prompt_dir.mkdir()
    prompt = "Chép trang thử nghiệm.".encode()
    (prompt_dir / "ocr_vi.md").write_bytes(prompt)
    monkeypatch.setattr(ocr, "files", lambda name: tmp_path)
    assert run(checkpoint, *arguments, "--force").exit_code == 0
    current = json.loads(output.read_bytes())
    assert current["prompt_sha"] == sha256(prompt).hexdigest()
    assert old_cache.read_bytes() == original
    assert api.parse.call_count == 2

    assert run(checkpoint, *arguments, "--force").exit_code == 0
    assert api.parse.call_count == 3

    schema = PageBlocks.model_json_schema()
    schema["description"] = "Changed schema"
    monkeypatch.setattr(PageBlocks, "model_json_schema", lambda: schema)
    assert run(checkpoint, *arguments).exit_code == 0
    assert json.loads(output.read_bytes())["schema_sha"] != current["schema_sha"]
    assert api.parse.call_count == 4

    image = checkpoint.parent / "pages/p0001.llm.png"
    image.write_bytes((image.parent / "p0003.llm.png").read_bytes())
    changed = manifest_at(checkpoint)
    changed.pages[0].llm_sha256 = sha256(image.read_bytes()).hexdigest()
    write_manifest(checkpoint, changed)
    assert run(checkpoint, *arguments).exit_code == 0
    assert (
        json.loads(output.read_bytes())["source_sha256"] == changed.pages[0].llm_sha256
    )
    assert api.parse.call_count == 5


def test_sync_isolates_image_and_schema_failures(checkpoint, api):
    (checkpoint.parent / "pages/p0001.llm.png").write_bytes(b"wrong image")
    api.parse.side_effect = [
        ValidationError.from_exception_data("bad OCR", []),
        PageBlocks.model_validate(page_payload(3)),
    ]
    result = run(checkpoint, "--pages", "1-3", "--sync")
    assert result.exit_code == 0, result.exception
    saved = manifest_at(checkpoint)
    assert [page.steps["ocr"] for page in saved.pages] == ["failed", "failed", "done"]
    assert "Hash ảnh OCR" in saved.pages[0].error
    assert "ValidationError" in saved.pages[1].error
    assert [call.kwargs["ref"].split(":")[1] for call in api.parse.call_args_list] == [
        "p0002",
        "p0003",
    ]


@pytest.mark.parametrize(
    "arguments", [("--pages", "2-1"), ("--pages", "2,,3"), ("--timeout", "nan")]
)
def test_bad_cli_selection_or_timeout_does_not_call_llm(checkpoint, api, arguments):
    assert run(checkpoint, *arguments).exit_code == 1
    assert api.mock_calls == []


@pytest.mark.parametrize(
    "bbox",
    [[-0.1, 0, 1, 1], [0, 0, 1.1, 1], [0.5, 0, 0.5, 1], [0, 0.8, 1, 0.7], [0, 0, 1]],
)
def test_schema_rejects_invalid_bbox(bbox):
    block = {**page_payload(1)["blocks"][0], "bbox": bbox}
    with pytest.raises(ValidationError, match="Bounding box"):
        Block.model_validate(block)


@pytest.mark.parametrize("block_id", ["p001-b01", "p0001-b001", "p0002-b01"])
def test_schema_rejects_invalid_block_id(block_id):
    payload = page_payload(1)
    payload["blocks"][0]["id"] = block_id
    with pytest.raises(ValidationError, match="Block ID"):
        PageBlocks.model_validate(payload)


def test_structured_schema_has_required_closed_objects():
    schema = PageBlocks.model_json_schema()
    for obj in (schema, schema["$defs"]["Block"]):
        assert obj["additionalProperties"] is False
        assert set(obj["required"]) == obj["properties"].keys()
    for forbidden in ("minimum", "maximum", "pattern", "minItems", "maxItems"):
        assert f'"{forbidden}"' not in json.dumps(schema)


def test_status_cost_sums_only_ocr_for_the_exact_book(monkeypatch):
    with create_engine("sqlite://").begin() as connection:
        connection.execute(text("ATTACH DATABASE ':memory:' AS aitutor"))
        connection.execute(
            text(
                "CREATE TABLE aitutor.llm_usage (task TEXT, ref TEXT, cost_usd_est NUMERIC)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO aitutor.llm_usage VALUES "
                "('ocr','test_book:p0001:aaa',0.12),('ocr','test_book:p0002:bbb',0.03),"
                "('ocr','testXbook:p0001:aaa',1),('ocr','test_book-t2:p0001:aaa',1),"
                "('kc','test_book:p0001:aaa',1)"
            )
        )
        monkeypatch.setattr(ocr, "get_session", lambda: Session(connection))
        assert ocr.ocr_cost("test_book") == Decimal("0.150000000")
        assert ocr.ocr_cost("unknown") == Decimal(0)


def test_status_handles_unavailable_cost(checkpoint, monkeypatch):
    monkeypatch.setattr(cli, "ocr_cost", Mock(side_effect=SQLAlchemyError))
    result = CliRunner().invoke(cli.app, ["status", "--book", checkpoint.parent.name])
    assert result.exit_code == 0
    assert "Chi phí OCR ước tính: không khả dụng" in result.stdout
