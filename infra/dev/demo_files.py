"""Prepare the demo export and keep generated credentials in the local .env."""

import argparse
import json
import re
import secrets
import shutil
import sys
import tempfile
from pathlib import Path

ENV_ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?([A-Z_]+)\s*=\s*(.*)$")


def replace_file(path: Path, content: bytes) -> None:
    """Publish a complete file from the same filesystem."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        candidate = Path(temporary.name)
    try:
        candidate.write_bytes(content)
        candidate.replace(path)
    finally:
        candidate.unlink(missing_ok=True)


def update_env(path: Path, updates: dict[str, str], *, prepare: bool = False) -> None:
    """Replace managed assignments while preserving other settings and comments."""
    original = path.read_bytes() if path.exists() else Path(".env.example").read_bytes()
    lines = (
        original.decode("utf-8-sig")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .split("\n")
    )
    if lines[-1] == "":
        lines.pop()
    if prepare:
        values = {
            match[1]: match[2].partition(" #")[0].strip().strip("'\"")
            for line in lines
            if (match := ENV_ASSIGNMENT.fullmatch(line))
            and not match[2].startswith("#")
        }
        if not values.get("DEMO_STUDENT_PASSWORD"):
            updates["DEMO_STUDENT_PASSWORD"] = "Aa7!" + secrets.token_hex(16)
        if values.get("AITUTOR_JWT_SECRET", "") in ("", "example-local-jwt-secret"):
            updates["AITUTOR_JWT_SECRET"] = secrets.token_hex(32)

    retained = [
        line
        for line in lines
        if not (match := ENV_ASSIGNMENT.fullmatch(line)) or match[1] not in updates
    ]
    retained.extend(f"{key}={value}" for key, value in updates.items())
    content = ("\n".join(retained) + "\n").encode("utf-8")
    if not path.exists() or content != original:
        replace_file(path, content)


def stage_export(source: Path, target: Path) -> None:
    """Stage the approved lesson packs, their XML files, solutions, and assets."""
    packs = sorted((source / "lesson_packs").glob("*.json"))
    if not packs:
        raise ValueError(f"Không tìm thấy lesson pack tại {source / 'lesson_packs'}.")

    (target / "lesson_packs").mkdir(parents=True)
    (target / "moodle").mkdir()
    for path in packs:
        shutil.copyfile(path, target / "lesson_packs" / path.name)
        shutil.copyfile(
            source / "moodle" / f"{path.stem}.xml",
            target / "moodle" / f"{path.stem}.xml",
        )
    shutil.copyfile(source / "solutions.json", target / "solutions.json")
    if (source / "assets").is_dir():
        shutil.copytree(source / "assets", target / "assets")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("exports", type=Path)
    prepare.add_argument("stage", type=Path)
    save = commands.add_parser("save-token")
    save.add_argument("provision", type=Path)
    publish = commands.add_parser("publish-map")
    publish.add_argument("source", type=Path)
    publish.add_argument("target", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            try:
                config = json.load(sys.stdin.buffer)
                book = config["services"]["moodle"]["environment"]["DEMO_BOOK"]
            except (KeyError, TypeError, ValueError):
                parser.exit(1, "Không đọc được cấu hình Docker Compose cho demo.\n")
            if not isinstance(book, str) or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_-]*", book
            ):
                parser.exit(1, "DEMO_BOOK không phải mã sách hợp lệ.\n")
            stage_export(args.exports / book, args.stage)
            update_env(Path(".env"), {}, prepare=True)
            print(book)
        elif args.action == "save-token":
            course_id, token = args.provision.read_text(encoding="utf-8").splitlines()
            if not re.fullmatch(r"[1-9][0-9]*", course_id) or not re.fullmatch(
                r"[0-9a-f]{32}", token
            ):
                raise ValueError
            update_env(Path(".env"), {"MOODLE_WS_TOKEN": token})
            print(course_id)
        else:
            replace_file(args.target, args.source.read_bytes())
    except (OSError, KeyError, TypeError, ValueError) as exc:
        if args.action == "save-token":
            parser.exit(1, "Không lưu được cấu hình dịch vụ Moodle vào .env.\n")
        parser.exit(1, f"Không chuẩn bị được tệp demo. {exc}\n")


if __name__ == "__main__":
    main()
