import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = ROOT / "infra/moodle/Dockerfile"
DEMO_SETUP = ROOT / "infra/dev/demo_setup.sh"


@pytest.mark.parametrize(
    ("manifest", "pin", "success"),
    [
        ("match", "unset", True),
        ("match", "match", True),
        ("mismatch", "match", False),
        ("missing-vi", "unset", False),
        ("match", "mismatch", False),
    ],
)
def test_moodle_language_pack_checksums(tmp_path, monkeypatch, manifest, pin, success):
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("POSIX shell required to run the Dockerfile commands")

    pack = b"Vietnamese language pack fixture"
    (tmp_path / "pack").write_bytes(pack)
    rows = f"vi_extra,{'0' * 32},Other pack\r\n"
    if manifest != "missing-vi":
        md5 = hashlib.md5(pack, usedforsecurity=False).hexdigest()
        rows += f"vi,{md5 if manifest == 'match' else '0' * 32}\r\n"
    (tmp_path / "manifest").write_bytes(rows.encode())

    monkeypatch.delenv("MOODLE_VI_SHA256", raising=False)
    if pin != "unset":
        sha256 = hashlib.sha256(pack).hexdigest() if pin == "match" else "0" * 64
        monkeypatch.setenv("MOODLE_VI_SHA256", sha256)

    _, _, run = DOCKERFILE.read_text(encoding="utf-8").partition("RUN set -eu;")
    script = "set -eu;" + run.split("\n\n", 1)[0]
    script = script.replace("/tmp/", "").replace("/opt/moodle-lang", "moodle-lang")
    stub_commands = """
curl() {
    case "$4" in
        https://download.moodle.org/langpack/4.5/languages.md5) cp manifest "$6" ;;
        https://download.moodle.org/download.php/direct/langpack/4.5/vi.zip)
            echo pack-download
            cp pack "$6" ;;
        *) return 22 ;;
    esac
}
php() {
    mkdir -p moodle-lang/vi
    touch moodle-lang/vi/langconfig.php
}
"""
    result = subprocess.run(
        [shell, "-s"],
        input=(stub_commands + script).encode(),
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )

    output = (result.stdout + result.stderr).decode(errors="replace")
    assert result.stdout.splitlines().count(b"pack-download") == 1, output
    assert (result.returncode == 0) is success, output
    assert (tmp_path / "moodle-lang/vi/langconfig.php").is_file() is success


def test_demo_checks_vietnamese_after_purge_and_before_import():
    script = DEMO_SETUP.read_text(encoding="utf-8")
    upgrade = script.index("/var/www/html/admin/cli/upgrade.php")
    purge = script.index(
        "--user www-data moodle php /var/www/html/admin/cli/purge_caches.php"
    )
    check = script.index('clean_param("vi", PARAM_LANG) !== "vi"')
    translation = script.index('!get_string_manager()->translation_exists("vi")')
    provision = script.index("infra/dev/provision_moodle.php")
    import_course = script.index("local/aitutor/cli/import_course.php")
    assert upgrade < purge < check < translation < provision < import_course


@pytest.mark.parametrize("check_exit", [0, 1])
def test_demo_stops_before_provision_if_vietnamese_check_fails(tmp_path, check_exit):
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("POSIX shell required to run the demo setup commands")

    script = DEMO_SETUP.read_text(encoding="utf-8")
    shell_options = script.splitlines()[1]
    setup = script.split("\nesac\n", 1)[1].split("\ncourse_id=", 1)[0]
    (tmp_path / "infra/dev").mkdir(parents=True)
    (tmp_path / "infra/dev/provision_moodle.php").touch()
    stub_commands = """
work_dir=.
compose() {
    [ "$1 $2 $3 $4 $5 $6" = 'exec -T --user www-data moodle php' ] || return 2
    case "${7:-}" in
        */upgrade.php) echo upgrade ;;
        */purge_caches.php) echo purge ;;
        -r) echo check; return "$check_exit" ;;
        '') echo provision >&2 ;;
        *) return 2 ;;
    esac
}
"""
    commands = f"{shell_options}\ncheck_exit={check_exit}\n{stub_commands}{setup}\n"
    result = subprocess.run(
        [shell, "-s"],
        input=commands.encode(),
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )

    assert result.returncode == check_exit, result.stderr.decode(errors="replace")
    assert result.stdout.splitlines() == [b"upgrade", b"purge", b"check"]
    assert result.stderr.splitlines() == ([b"provision"] if check_exit == 0 else [])
