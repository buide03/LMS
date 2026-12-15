"""Prepare a UTF-8 roster and publish a private credential CSV after Moodle commits."""

import argparse
import csv
import hashlib
import io
import json
import re
import secrets
import subprocess
import unicodedata
from collections import Counter
from pathlib import Path

from infra.dev.demo_files import replace_file

COLUMNS = ("họ", "tên", "lớp")
OUTPUT_COLUMNS = (*COLUMNS, "username", "mật khẩu tạm")


def roster(path: Path, role: str) -> list[dict[str, str]]:
    """Assign stable identities, including different identities for homonyms."""
    rows = []
    occurrences: Counter[tuple[str, ...]] = Counter()
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        reader.fieldnames = [
            unicodedata.normalize("NFC", key.strip().casefold())
            for key in reader.fieldnames or []
        ]
        keys = set(reader.fieldnames)
        if not set(COLUMNS) <= keys or len(keys) != len(reader.fieldnames):
            raise ValueError("CSV phải có các cột họ, tên, lớp và có thể có cột email.")

        for number, row in enumerate(reader, start=2):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"Sai số cột ở dòng {number}.")
            fields = tuple(
                unicodedata.normalize("NFC", " ".join(row[key].split()))
                for key in COLUMNS
            )
            if any(
                not field or len(field) > 100 or not field.isprintable()
                for field in fields
            ):
                raise ValueError(f"Họ, tên hoặc lớp không hợp lệ ở dòng {number}.")
            last, first, group = fields
            identity = tuple(field.casefold() for field in fields)
            occurrences[identity] += 1
            encoded = json.dumps(
                (role, identity, occurrences[identity]), ensure_ascii=False
            ).encode()
            digest = hashlib.sha256(encoded).hexdigest()
            ascii_name = (
                unicodedata.normalize(
                    "NFKD", f"{first} {last}".casefold().replace("đ", "d")
                )
                .encode("ascii", "ignore")
                .decode()
            )
            slug = re.sub(r"[^a-z0-9]+", ".", ascii_name).strip(".")[:40].rstrip(".")
            prefix = "hs" if role == "student" else "gv"
            username = f"{prefix}.{slug or 'user'}.{digest[:24]}"
            rows.append(
                {
                    "firstname": first,
                    "lastname": last,
                    "class": group,
                    "idnumber": f"lms-roster:{digest}",
                    "username": username,
                    "email": row.get("email", "").strip().lower()
                    or f"{username}@example.invalid",
                }
            )
    if not rows:
        raise ValueError("CSV chưa có tài khoản.")
    return rows


def previous_passwords(path: Path) -> dict[str, str]:
    """Read passwords from a private output or an interrupted import."""
    if not path.exists():
        return {}
    path.chmod(0o600)
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        if reader.fieldnames != list(OUTPUT_COLUMNS):
            raise ValueError("Tệp tài khoản đã tồn tại và có định dạng khác.")
        return {
            row["username"]: row["mật khẩu tạm"]
            for row in reader
            if row["mật khẩu tạm"]
        }


def write_credentials(
    path: Path, rows: list[dict[str, str]], usable: list[bool]
) -> None:
    """Write a UTF-8 CSV with a BOM for Excel and neutralize spreadsheet formulas."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(OUTPUT_COLUMNS)
    for row, valid in zip(rows, usable, strict=True):
        values = [row[key] for key in ("lastname", "firstname", "class", "username")]
        writer.writerow(
            [
                *("'" + value if value[0] in "=+-@" else value for value in values),
                row["password"] if valid else "",
            ]
        )
    replace_file(path, output.getvalue().encode("utf-8-sig"))


def _temporary_password() -> str:
    """Generate a readable password with at least one lowercase letter and digit."""
    letters = "abcdefghjkmnpqrstuvwxyz"
    digits = "23456789"
    middle = "".join(secrets.choice(letters + digits) for _ in range(14))
    return secrets.choice(letters) + middle + secrets.choice(digits)


def provision(source: Path, output: Path, role: str, course: str) -> int:
    """Apply the roster over stdin and recover initial passwords after interrupted runs."""
    pending = output.with_name(f".{output.name}.pending")
    if source.resolve() in (output.resolve(), pending.resolve()):
        raise ValueError("Chọn tệp danh sách và tệp tài khoản riêng.")
    if output.is_symlink() or pending.is_symlink():
        raise ValueError("Chọn đường dẫn tệp tài khoản trực tiếp.")

    rows = roster(source, role)
    previous = previous_passwords(output) | previous_passwords(pending)
    for row in rows:
        row["password"] = previous.get(row["username"]) or _temporary_password()
    write_credentials(pending, rows, [True] * len(rows))
    result = subprocess.run(
        [
            "bash",
            "infra/prod/compose.sh",
            "exec",
            "-T",
            "--user",
            "www-data",
            "moodle",
            "php",
            "/opt/lms-prod/accounts.php",
            role,
            course,
        ],
        input=json.dumps(rows, ensure_ascii=False).encode(),
        capture_output=True,
        check=False,
    )
    try:
        usable = json.loads(result.stdout) if result.returncode == 0 else None
    except (UnicodeError, ValueError):
        usable = None
    if (
        not isinstance(usable, list)
        or len(usable) != len(rows)
        or any(type(flag) is not bool for flag in usable)
    ):
        raise RuntimeError(
            "Moodle chưa xác nhận ghi danh. Kiểm tra mã khoá và danh sách rồi chạy lại."
        )
    write_credentials(output, rows, usable)
    pending.unlink()
    return len(rows)


def main() -> None:
    """Print a count while keeping account rows and Moodle diagnostics private."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=["student", "teacher"])
    parser.add_argument("course")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        count = provision(args.input, args.output, args.role, args.course)
    except (OSError, UnicodeError, csv.Error):
        parser.exit(
            1,
            "Không đọc hoặc ghi được CSV. Kiểm tra UTF-8, cú pháp CSV và quyền tệp.\n",
        )
    except (RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Đã ghi danh {count} tài khoản. Danh sách nằm trong tệp CSV đã chọn.")


if __name__ == "__main__":
    main()
