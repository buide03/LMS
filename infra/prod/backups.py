"""Back up or restore a quiesced production stack."""

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import BinaryIO

RUNTIME = ("moodle", "agent", "moodle-cron", "caddy")
DUMP = "postgres.dump"
MOODLE_DATA = "moodledata.tar.gz"
EXPORT = "export.tar.gz"
PAYLOADS = (DUMP, MOODLE_DATA, EXPORT)
MANIFEST = "sha256.json"
BACKUP_NAME = re.compile(r"\d{8}T\d{12}Z")
DATA = Path("data")
BACKUPS = DATA / "backups"

PG_DUMP = (
    'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --no-owner --no-privileges'
)
PG_RESTORE = """
    dropdb -U "$POSTGRES_USER" --maintenance-db=postgres --force --if-exists -- "$POSTGRES_DB"
    createdb -U "$POSTGRES_USER" --maintenance-db=postgres -- "$POSTGRES_DB"
    exec pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --single-transaction --no-owner --no-privileges
"""
MOODLE_RESTORE = """
    find /var/www/moodledata -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
    chmod 0700 /var/www/moodledata
    chown www-data:www-data /var/www/moodledata
    exec tar -C /var/www/moodledata --numeric-owner -xzpf -
"""


def compose(
    *args: str,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | int | None = None,
    private: bool = False,
) -> bytes:
    """Run Compose without printing private archive or database diagnostics."""
    result = subprocess.run(
        ["bash", "infra/prod/compose.sh", *args],
        stdin=stdin,
        stdout=stdout,
        stderr=subprocess.DEVNULL if private else None,
        check=True,
    )
    return result.stdout or b""


def hashes(directory: Path) -> dict[str, str]:
    """Hash exactly the three parts required for a restore."""
    result = {}
    for name in PAYLOADS:
        with (directory / name).open("rb") as source:
            result[name] = hashlib.file_digest(source, "sha256").hexdigest()
    return result


def verify_archive(path: Path, root: str | None = None) -> None:
    """Validate archive paths, entry types and the gzip stream including its CRC."""
    with gzip.open(path, "rb") as compressed:
        with tarfile.open(fileobj=compressed, mode="r|") as archive:
            seen = False
            for entry in archive:
                name = PurePosixPath(entry.name)
                if (
                    name.is_absolute()
                    or ".." in name.parts
                    or "\\" in entry.name
                    or (root is not None and name.parts[:1] != (root,))
                    or (
                        not seen
                        and root is not None
                        and (name.parts != (root,) or not entry.isdir())
                    )
                    or not (entry.isdir() or entry.isfile())
                ):
                    raise ValueError
                seen = True
            if not seen:
                raise ValueError
        while compressed.read(1024 * 1024):
            pass


def verify(directory: Path) -> None:
    """Reject incomplete or damaged backups before changing the live stack."""
    with (directory / MANIFEST).open(encoding="ascii") as manifest:
        if json.load(manifest) != hashes(directory):
            raise ValueError
    with (directory / DUMP).open("rb") as dump:
        if dump.read(5) != b"PGDMP":
            raise ValueError
    verify_archive(directory / MOODLE_DATA)
    verify_archive(directory / EXPORT, "export")


def check_dump(path: Path) -> None:
    """Have PostgreSQL tooling read the full dump, including table data."""
    with path.open("rb") as source:
        compose(
            "exec",
            "-T",
            "postgres",
            "pg_restore",
            "--file=/dev/null",
            stdin=source,
            stdout=subprocess.DEVNULL,
            private=True,
        )


def backup() -> Path:
    """Quiesce application writes and retain the latest fourteen complete backups."""
    BACKUPS.mkdir(mode=0o700, parents=True, exist_ok=True)
    BACKUPS.chmod(0o700)
    running = set(
        compose("ps", "--status", "running", "--services", stdout=subprocess.PIPE)
        .decode()
        .splitlines()
    )
    if "postgres" not in running:
        raise RuntimeError("PostgreSQL phải đang chạy để sao lưu.")
    stopped = tuple(service for service in RUNTIME if service in running)
    published = BACKUPS / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    with TemporaryDirectory(prefix=".backup-", dir=BACKUPS) as temporary:
        directory = Path(temporary) / "snapshot"
        directory.mkdir(mode=0o700)
        try:
            if stopped:
                compose("stop", "--timeout", "60", *reversed(stopped))
            with (directory / DUMP).open("wb") as target:
                compose(
                    "exec",
                    "-T",
                    "postgres",
                    "sh",
                    "-ec",
                    PG_DUMP,
                    stdout=target,
                    private=True,
                )
            with (directory / MOODLE_DATA).open("wb") as target:
                compose(
                    "run",
                    "--rm",
                    "--no-deps",
                    "-T",
                    "--user",
                    "root",
                    "--entrypoint",
                    "tar",
                    "moodle",
                    "-C",
                    "/var/www/moodledata",
                    "--numeric-owner",
                    "-czf",
                    "-",
                    ".",
                    stdout=target,
                    private=True,
                )
            with tarfile.open(directory / EXPORT, "w:gz") as archive:
                archive.add(DATA / "export", arcname="export")
        finally:
            if stopped:
                compose("start", *stopped)

        check_dump(directory / DUMP)
        (directory / MANIFEST).write_text(
            json.dumps(hashes(directory)) + "\n", encoding="ascii"
        )
        verify(directory)
        directory.rename(published)

    snapshots = sorted(
        path
        for path in BACKUPS.iterdir()
        if BACKUP_NAME.fullmatch(path.name) and path.is_dir() and not path.is_symlink()
    )
    for expired in snapshots[:-14]:
        shutil.rmtree(expired)
    return published


def restore(directory: Path) -> None:
    """Verify a snapshot, replace the data and restart the production services."""
    verify(directory)
    # Stage the host files before taking the live services offline.
    with TemporaryDirectory(prefix=".restore-", dir=DATA) as temporary:
        stage = Path(temporary)
        with tarfile.open(directory / EXPORT, "r:gz") as archive:
            archive.extractall(stage, filter="data")

        compose("up", "-d", "--wait", "postgres", "redis")
        check_dump(directory / DUMP)
        compose("stop", "--timeout", "60", *reversed(RUNTIME))
        with (directory / DUMP).open("rb") as source:
            compose(
                "exec",
                "-T",
                "postgres",
                "sh",
                "-ec",
                PG_RESTORE,
                stdin=source,
                private=True,
            )
        with (directory / MOODLE_DATA).open("rb") as source:
            compose(
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "--user",
                "root",
                "--entrypoint",
                "/bin/sh",
                "moodle",
                "-ec",
                MOODLE_RESTORE,
                stdin=source,
                private=True,
            )

        export = DATA / "export"
        previous = stage / "previous"
        if export.exists():
            export.rename(previous)
        try:
            (stage / "export").rename(export)
        except OSError:
            if previous.exists():
                previous.rename(export)
            raise

        compose("exec", "-T", "redis", "redis-cli", "-n", "1", "FLUSHDB")
        compose(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--user",
            "www-data",
            "--entrypoint",
            "php",
            "moodle",
            "/var/www/html/admin/cli/purge_caches.php",
        )
        compose(
            "up",
            "-d",
            "--no-deps",
            "--force-recreate",
            "--wait",
            "--wait-timeout",
            "900",
            *RUNTIME[:-1],
        )
        compose("up", "-d", "--wait", "caddy")


def main() -> None:
    """Run the locked backup or explicitly requested restore."""
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("backup")
    check = commands.add_parser("verify")
    check.add_argument("directory", type=Path)
    recover = commands.add_parser("restore")
    recover.add_argument("--replace", action="store_true", required=True)
    recover.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "backup":
            print(f"Đã sao lưu và kiểm tra {backup()}.")
        elif args.action == "verify":
            verify(args.directory)
            print("Đã kiểm tra SHA-256 và định dạng của bản sao lưu.")
        else:
            restore(args.directory)
            print("Đã khôi phục dữ liệu và khởi động lại dịch vụ.")
    except (
        OSError,
        EOFError,
        ValueError,
        tarfile.TarError,
        subprocess.CalledProcessError,
    ) as exc:
        parser.exit(
            1,
            f"Tác vụ {args.action} thất bại ({type(exc).__name__}). Kiểm tra bản sao và trạng thái dịch vụ.\n",
        )
    except RuntimeError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
