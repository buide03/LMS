"""Prepare production deployment files without writing secrets to the terminal."""

import argparse
import json
import re
import secrets
import sys
from pathlib import Path

from infra.dev.demo_files import ENV_ASSIGNMENT, replace_file, stage_export, update_env

ENV_FILE = Path(".env")
DOMAIN = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]"
)
EMPTY_VALUE = re.compile(r"(?:''|\"\")?(?:\s*#.*)?")
PHOENIX_PLACEHOLDER = "example-replaced-by-bootstrap"


def has_value(path: Path, key: str) -> bool:
    """Check whether the last assignment has a value without expanding dotenv syntax."""
    value = ""
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if (match := ENV_ASSIGNMENT.fullmatch(line)) and match[1] == key:
            value = match[2].strip()
    return EMPTY_VALUE.fullmatch(value) is None and not (
        key.startswith("PHOENIX_") and value == PHOENIX_PLACEHOLDER
    )


def prepare_env(path: Path, template: Path) -> None:
    """Fill only blank managed secrets and keep the dotenv file private."""
    if not path.exists():
        replace_file(path, template.read_bytes())
    path.chmod(0o600)
    updates = {}
    for key in (
        "POSTGRES_PASSWORD",
        "MOODLE_ADMIN_PASSWORD",
        "AITUTOR_JWT_SECRET",
        "PHOENIX_SECRET",
        "PHOENIX_DEFAULT_ADMIN_INITIAL_PASSWORD",
        "PHOENIX_POSTGRES_PASSWORD",
    ):
        if not has_value(path, key):
            prefix = {
                "MOODLE_ADMIN_PASSWORD": "Aa7!",
                "PHOENIX_DEFAULT_ADMIN_INITIAL_PASSWORD": "Aa7!",
                "PHOENIX_SECRET": "a7",
            }.get(key, "")
            updates[key] = prefix + secrets.token_hex(32)
    if updates:
        update_env(path, updates)


def prepare_export(config: dict, exports: Path, stage: Path) -> str:
    """Validate the resolved host/provider and stage the approved export."""
    services = config["services"]
    domain = services["caddy"]["environment"]["LMS_DOMAIN"]
    if not DOMAIN.fullmatch(domain):
        raise ValueError(
            "LMS_DOMAIN phải là tên miền DNS viết thường, không có scheme hoặc port."
        )
    agent = services["agent"]["environment"]
    try:
        routing = json.loads(agent["LLM_PROVIDER_BY_TASK"] or "{}")
        if not isinstance(routing, dict) or any(
            not isinstance(value, str) for value in routing.values()
        ):
            raise ValueError
    except ValueError:
        raise ValueError(
            "LLM_PROVIDER_BY_TASK phải là một đối tượng JSON ánh xạ tên tác vụ sang provider."
        ) from None
    providers = set(routing.values()) | {agent["LLM_DEFAULT_PROVIDER"]}
    for provider in providers:
        if provider not in ("openai", "anthropic"):
            raise ValueError("Provider LLM phải là openai hoặc anthropic.")
        if not agent[f"{provider.upper()}_API_KEY"].strip() or (
            provider == "openai" and not agent["OPENAI_MODEL"].strip()
        ):
            raise ValueError(
                "Thiếu API key hoặc model của provider đã chọn trong .env."
            )
    pack_dir = agent["TUTOR_LESSON_PACK_DIR"]
    match = re.fullmatch(
        r"/var/lib/lms/export/([A-Za-z0-9][A-Za-z0-9_-]*)/lesson_packs", pack_dir
    )
    if not match:
        raise ValueError("LMS_BOOK không phải mã thư mục export hợp lệ.")
    book = match[1]
    try:
        stage_export(exports / book, stage)
    except (OSError, ValueError):
        raise ValueError(
            "Thiếu lesson pack, Moodle XML hoặc solutions.json trong export."
        ) from None
    return book


def save_token(env: Path, provision: Path) -> str:
    """Save a freshly issued Moodle token without replacing a configured one."""
    course_id, token = provision.read_text(encoding="utf-8").splitlines()
    if not re.fullmatch(r"[1-9][0-9]*", course_id) or not re.fullmatch(
        r"[0-9a-f]{32}", token
    ):
        raise ValueError
    # Moodle validates an existing effective token against its restricted service.
    if not has_value(env, "MOODLE_WS_TOKEN"):
        update_env(env, {"MOODLE_WS_TOKEN": token})
    return course_id


def main() -> None:
    """Run one file preparation step with diagnostic messages free of secret values."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("init-env")
    prepare = commands.add_parser("prepare")
    prepare.add_argument("stage", type=Path)
    save = commands.add_parser("save-token")
    save.add_argument("provision", type=Path)
    publish = commands.add_parser("publish-map")
    publish.add_argument("source", type=Path)
    publish.add_argument("target", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "init-env":
            prepare_env(ENV_FILE, Path("infra/prod/.env.example"))
        elif args.action == "prepare":
            try:
                config = json.load(sys.stdin.buffer)
            except ValueError:
                parser.exit(1, "Không đọc được cấu hình Compose.\n")
            try:
                book = prepare_export(config, Path("data/export"), args.stage)
            except ValueError as exc:
                parser.exit(1, f"{exc}\n")
            environment = config["services"]["agent"]["environment"]
            if not (environment.get("ANALYTICS_ADMIN_EMAIL") or "").strip():
                print(
                    "Cảnh báo: ANALYTICS_ADMIN_EMAIL trong .env đang để trống. "
                    "Timer vẫn dọn trace hết hạn. Điền địa chỉ email quản trị "
                    "để nhận cảnh báo guardrail.",
                    file=sys.stderr,
                )
            print(book)
        elif args.action == "save-token":
            print(save_token(ENV_FILE, args.provision))
        else:
            replace_file(args.target, args.source.read_bytes())
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.exit(
            1, f"Không hoàn tất được bước {args.action} ({type(exc).__name__}).\n"
        )


if __name__ == "__main__":
    main()
