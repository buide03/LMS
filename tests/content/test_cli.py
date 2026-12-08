import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lms.content import cli
from lms.content.manifest import read_manifest, write_manifest
from lms.content.pages import book_manifest_path


def run_content(*arguments: str) -> subprocess.CompletedProcess[str]:
    executable = Path(sys.executable).with_name(
        "lms-content.exe" if os.name == "nt" else "lms-content"
    )
    return subprocess.run(
        [str(executable), *arguments],
        check=False,
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "cp1252"},
    )


def test_content_entry_point_renders_and_prints_progress(
    data_root: Path, catalog_entry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    book_id = catalog_entry["book_id"]
    initial = run_content("status", "--book", book_id)
    assert initial.returncode == 0, initial.stderr
    assert "chưa được tách trang" in initial.stdout

    render = run_content("pages", "--book", book_id)
    assert render.returncode == 0, render.stderr
    assert "Đã chuẩn bị 3 trang PDF" in render.stdout

    path = book_manifest_path(data_root, book_id)
    manifest = read_manifest(path, book_id)
    manifest.pages[0].steps["ocr"] = "done"
    manifest.pages[1].steps["ocr"] = "failed"
    manifest.pages[0].steps["figures"] = "done"
    write_manifest(path, manifest)

    monkeypatch.setattr(cli, "ocr_cost", lambda book: Decimal("0.123456789"))
    status = CliRunner().invoke(cli.app, ["status", "--book", book_id])
    assert status.exit_code == 0, status.exception
    assert f"Sách {book_id} · Số trang PDF: 3" in status.stdout
    assert [line.split() for line in status.stdout.splitlines()[1:-2]] == [
        ["Bước", "Hoàn", "tất", "Chờ", "Lỗi"],
        ["Tách", "trang", "3", "0", "0"],
        ["FIGURES", "1", "2", "0"],
        ["OCR", "1", "1", "1"],
        ["QA", "0", "3", "0"],
    ]
    assert status.stdout.splitlines()[-2] == "QA: 0 trang có lỗi, 0 trang có cảnh báo."
    assert status.stdout.splitlines()[-1] == "Chi phí OCR ước tính: $0.123456789"


def test_content_help_uses_utf8() -> None:
    result = run_content("--help")
    assert result.returncode == 0, result.stderr
    assert "Xử lý nội dung sách." in result.stdout


@pytest.mark.parametrize(
    ("problem", "expected"),
    [
        ("missing", "Không tìm thấy tệp PDF"),
        ("corrupt", "Tệp PDF bị hỏng hoặc không hợp lệ"),
    ],
)
def test_pages_command_reports_pdf_errors_in_vietnamese(
    data_root: Path, catalog_entry: dict, problem: str, expected: str
) -> None:
    path = data_root / "raw" / catalog_entry["file"]
    if problem == "missing":
        path.unlink()
    else:
        path.write_bytes(b"deliberately invalid synthetic file")

    result = run_content("pages", "--book", catalog_entry["book_id"])
    assert result.returncode != 0
    assert expected in result.stderr
    assert path.name in result.stderr
