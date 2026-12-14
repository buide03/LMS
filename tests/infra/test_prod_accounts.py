import csv
import json
import os
import re
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from infra.prod import accounts


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_roster_parses_vietnamese_and_distinguishes_homonyms(tmp_path, encoding):
    source = tmp_path / "students.csv"
    source.write_text(
        'HỌ,tên,lớp,email\n"Đặng Nguyễn",Ánh,8A,\nĐặng Nguyễn,Ánh,8A,\nĐặng Nguyễn,Ánh,8B,\n'
        "Ngô,Hiếu,8A,HIEU@example.org\n",
        encoding=encoding,
    )

    rows = accounts.roster(source, "student")
    assert rows == accounts.roster(source, "student")
    assert len({row["username"] for row in rows}) == 4
    assert len({row["idnumber"] for row in rows}) == 4
    assert rows[0]["username"].startswith("hs.anh.dang.nguyen.")
    assert rows[0]["email"] == rows[0]["username"] + "@example.invalid"
    assert rows[3]["email"] == "hieu@example.org"
    assert all(re.fullmatch(r"[a-z0-9.]+", row["username"]) for row in rows)
    assert accounts.roster(source, "teacher")[0]["username"].startswith("gv.")


@pytest.mark.parametrize(
    "body",
    ["họ,tên\nA,B\n", "họ,tên,lớp\nA,B\n", "họ,tên,lớp\nA,,8A\n", "họ,tên,lớp\n"],
)
def test_roster_rejects_invalid_rows_before_creating_accounts(tmp_path, body):
    source = tmp_path / "bad.csv"
    source.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError):
        accounts.roster(source, "student")


@pytest.mark.parametrize("index", [0, -1])
def test_temporary_password_is_readable_and_meets_policy(monkeypatch, index):
    def choose(alphabet):
        assert set(alphabet).isdisjoint("0O1lI")
        return alphabet[index]

    monkeypatch.setattr(accounts.secrets, "choice", choose)
    password = accounts._temporary_password()

    assert re.fullmatch(r"[a-z0-9]{10,}", password)
    assert re.search(r"[a-z]", password)
    assert re.search(r"[0-9]", password)


def test_account_import_recovers_pending_credentials_without_logging(
    tmp_path, monkeypatch, capsys
):
    source = tmp_path / "students.csv"
    source.write_text("họ,tên,lớp\nNguyễn,An,8A\nVũ,Đạt,=8+1\n", encoding="utf-8")
    output = tmp_path / "teacher.csv"
    calls = []

    def moodle(command, *, input, capture_output, check):
        assert command[-3:] == ["/opt/lms-prod/accounts.php", "student", "TOAN-ONTAP"]
        assert capture_output and not check
        rows = json.loads(input)
        calls.append(rows)
        if len(calls) == 1:
            return CompletedProcess(command, 1, b"", rows[0]["password"].encode())
        result = [True, len(calls) == 2]
        return CompletedProcess(command, 0, json.dumps(result).encode(), b"")

    monkeypatch.setattr(accounts.subprocess, "run", moodle)
    monkeypatch.setattr(
        "sys.argv", ["accounts", "student", "TOAN-ONTAP", str(source), str(output)]
    )

    with pytest.raises(SystemExit):
        accounts.main()
    assert not output.exists()
    pending = tmp_path / ".teacher.csv.pending"
    assert pending.is_file()
    accounts.main()
    assert calls[0] == calls[1]
    assert not pending.exists()
    accounts.main()
    assert calls[1] == calls[2]
    with output.open(encoding="utf-8-sig", newline="") as target:
        rows = list(csv.DictReader(target))
    assert rows[0]["mật khẩu tạm"] == calls[0][0]["password"]
    assert rows[1]["mật khẩu tạm"] == ""
    assert rows[1]["lớp"] == "'=8+1"
    if os.name != "nt":
        assert output.stat().st_mode & 0o777 == 0o600
    captured = capsys.readouterr()
    for row in calls[0]:
        assert row["password"] not in captured.out + captured.err
    assert "Đã ghi danh 2 tài khoản." in captured.out


def test_new_php_files_keep_moodle_gpl_boilerplate():
    root = Path(__file__).resolve().parents[2]
    reference = root / "moodle/local/aitutor/classes/external/get_attempt_detail.php"
    boilerplate = reference.read_text(encoding="utf-8").split("/**", 1)[0]
    for script in (root / "infra/prod").glob("*.php"):
        assert script.read_text(encoding="utf-8").startswith(boilerplate)
