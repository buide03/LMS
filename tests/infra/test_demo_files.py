import codecs
import io
import json
import re
import shutil
from pathlib import Path

import pytest

from infra.dev.demo_files import main, stage_export, update_env

EXPORT_FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "moodle/local/aitutor/tests/fixtures/import_export"
)


def test_prepare_env_generates_credentials_once_with_utf8_lf(tmp_path):
    path = tmp_path / ".env"
    path.write_bytes(
        codecs.BOM_UTF8
        + (
            "# Dữ liệu thử nghiệm\r\n"
            "DEMO_STUDENT_PASSWORD= # generated\r\n"
            "AITUTOR_JWT_SECRET='example-local-jwt-secret' # replace\r\n"
            "MOODLE_ADMIN_PASSWORD='a # b'\r\n"
        ).encode()
    )

    update_env(path, {}, prepare=True)

    first = path.read_bytes()
    assert not first.startswith(codecs.BOM_UTF8)
    assert b"\r" not in first
    text = first.decode()
    assert "# Dữ liệu thử nghiệm\n" in text
    assert "MOODLE_ADMIN_PASSWORD='a # b'\n" in text
    assert re.search(r"^DEMO_STUDENT_PASSWORD=Aa7![0-9a-f]{32}$", text, re.MULTILINE)
    assert re.search(r"^AITUTOR_JWT_SECRET=[0-9a-f]{64}$", text, re.MULTILINE)
    assert text.count("DEMO_STUDENT_PASSWORD=") == 1
    assert text.count("AITUTOR_JWT_SECRET=") == 1
    update_env(path, {}, prepare=True)
    assert path.read_bytes() == first


def test_save_token_replaces_duplicates_and_only_prints_course_id(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    env = Path(".env")
    env.write_text(
        "MOODLE_WS_TOKEN=stale\nexport MOODLE_WS_TOKEN=other\n"
        "DEMO_STUDENT_PASSWORD=demo-only\n",
        encoding="utf-8",
    )
    token = "a" * 32
    provision = Path("provision")
    provision.write_text(f"12\n{token}\n", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["demo_files.py", "save-token", str(provision)])

    main()

    assert capsys.readouterr().out == "12\n"
    assert env.read_text(encoding="utf-8") == (
        f"DEMO_STUDENT_PASSWORD=demo-only\nMOODLE_WS_TOKEN={token}\n"
    )


def test_invalid_provision_leaves_env_untouched(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    env = Path(".env")
    env.write_bytes(b"MOODLE_WS_TOKEN=keep\n")
    provision = Path("provision")
    provision.write_text("12\nunexpected-private-output\n", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["demo_files.py", "save-token", str(provision)])

    with pytest.raises(SystemExit) as error:
        main()

    assert error.value.code == 1
    assert env.read_bytes() == b"MOODLE_WS_TOKEN=keep\n"
    captured = capsys.readouterr()
    assert not captured.out
    assert "unexpected-private-output" not in captured.err


def test_stage_export_includes_multiple_chapters(tmp_path):
    source = shutil.copytree(EXPORT_FIXTURE, tmp_path / "source")
    stage = tmp_path / "stage"
    chapter_two = "demo9.C2.L3"
    (source / "lesson_packs" / f"{chapter_two}.json").write_text(
        json.dumps({"chapter": {"no": 2}, "lesson_id": chapter_two}), encoding="utf-8"
    )
    (source / "moodle" / f"{chapter_two}.xml").write_text("<quiz/>", encoding="utf-8")
    solutions_file = source / "solutions.json"
    solutions = json.loads(solutions_file.read_text(encoding="utf-8"))
    solutions.append({"lesson_id": chapter_two, "question_id": f"{chapter_two}.Q001"})
    solutions_file.write_text(json.dumps(solutions), encoding="utf-8")

    stage_export(source, stage)

    assert sorted(path.name for path in (stage / "lesson_packs").iterdir()) == [
        "demo9.C1.L1.json",
        "demo9.C1.L2.json",
        "demo9.C2.L3.json",
    ]
    assert sorted(path.name for path in (stage / "moodle").iterdir()) == [
        "demo9.C1.L1.xml",
        "demo9.C1.L2.xml",
        "demo9.C2.L3.xml",
    ]
    assert (stage / "solutions.json").read_bytes() == solutions_file.read_bytes()
    assert (stage / "assets/number-line.svg").is_file()


def compose_config(book):
    config = {"services": {"moodle": {"environment": {"DEMO_BOOK": book}}}}
    return json.dumps(config).encode()


def test_prepare_uses_compose_book(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path(".env.example").write_text("# Demo\n", encoding="utf-8")
    shutil.copytree(EXPORT_FIXTURE, tmp_path / "exports" / "custom-book")
    monkeypatch.setattr("sys.argv", ["demo_files.py", "prepare", "exports", "stage"])
    monkeypatch.setattr(
        "sys.stdin", io.TextIOWrapper(io.BytesIO(compose_config("custom-book")))
    )

    main()

    assert capsys.readouterr().out == "custom-book\n"
    assert Path("stage/lesson_packs/demo9.C1.L1.json").is_file()
    assert b"DEMO_STUDENT_PASSWORD=" in Path(".env").read_bytes()


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (b"unexpected-private-output", "Không đọc được cấu hình Docker Compose"),
        (compose_config("../outside"), "DEMO_BOOK không phải mã sách hợp lệ"),
        (compose_config("missing-book"), "Không tìm thấy lesson pack"),
    ],
)
def test_prepare_fails_before_writing_env(
    tmp_path, monkeypatch, capsys, config, message
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["demo_files.py", "prepare", "exports", "stage"])
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(config)))

    with pytest.raises(SystemExit) as error:
        main()

    assert error.value.code == 1
    captured = capsys.readouterr()
    assert message in captured.err
    assert "unexpected-private-output" not in captured.err
    assert not captured.out
    assert not Path(".env").exists()
