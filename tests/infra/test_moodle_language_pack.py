import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

DOCKERFILE = Path(__file__).resolve().parents[2] / "infra/moodle/Dockerfile"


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
