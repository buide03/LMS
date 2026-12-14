import re
import shutil
import subprocess
from pathlib import Path

import pytest

DEMO_SETUP = Path(__file__).resolve().parents[2] / "infra/dev/demo_setup.sh"
CHECK_COMMAND = "compose exec -T agent sh -c '"


def test_demo_leaves_lesson_pack_path_to_compose():
    script = DEMO_SETUP.read_text(encoding="utf-8")
    assert not re.search(r"""(?m)^\s*export\s+TUTOR_LESSON_PACK_DIR=["']?/""", script)


def test_demo_checks_tutor_path_after_agent_starts_and_before_ingest():
    script = DEMO_SETUP.read_text(encoding="utf-8")
    start = script.index("compose up --build --wait agent nginx")
    check = script.index(CHECK_COMMAND)
    ingest = script.index("compose exec -T agent lms-rag ingest")
    assert start < check < ingest


@pytest.mark.parametrize(
    ("pack_dir", "error"),
    [
        ("", "phải là đường dẫn POSIX tuyệt đối"),
        (
            "C:/Program Files/Git/var/lib/lms/export/ontap-lt/lesson_packs",
            "phải là đường dẫn POSIX tuyệt đối",
        ),
        ("./missing", "Không tìm thấy thư mục lesson pack"),
        ("./pack.json", "Không tìm thấy thư mục lesson pack"),
        ("./empty", "Không tìm thấy tệp lesson pack .json"),
        ("./only directories", "Không tìm thấy tệp lesson pack .json"),
        ("./lesson packs", ""),
    ],
)
def test_demo_tutor_path_check_without_docker(tmp_path, monkeypatch, pack_dir, error):
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("POSIX shell required to run the demo setup commands")

    (tmp_path / "pack.json").write_text("{}", encoding="utf-8")
    (tmp_path / "empty").mkdir()
    (tmp_path / "only directories" / "directory.json").mkdir(parents=True)
    (tmp_path / "lesson packs").mkdir()
    (tmp_path / "lesson packs" / "lesson.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("TUTOR_LESSON_PACK_DIR", "host-value")
    monkeypatch.setenv("TEST_PACK_DIR", pack_dir)

    script = DEMO_SETUP.read_text(encoding="utf-8")
    shell_options = script.splitlines()[1]
    start = script.index(CHECK_COMMAND)
    end = script.index("\n'", start) + 2
    stub_commands = """
compose() (
    [ "$1 $2 $3 $4 $5" = "exec -T agent sh -c" ] || exit 2
    case "${TEST_PACK_DIR:-}" in
        ./*) export TUTOR_LESSON_PACK_DIR="$PWD/${TEST_PACK_DIR#./}" ;;
        *) export TUTOR_LESSON_PACK_DIR="${TEST_PACK_DIR:-}" ;;
    esac
    shift 3
    "$@"
)
"""
    commands = f"{shell_options}\n{stub_commands}{script[start:end]}\necho ready\n"
    result = subprocess.run(
        [shell, "-s"],
        input=commands.encode(),
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )

    stderr = result.stderr.decode(errors="replace")
    if error:
        assert result.returncode == 1, stderr
        assert error in stderr
        assert result.stdout == b""
    else:
        assert result.returncode == 0, stderr
        assert result.stdout.splitlines() == [b"ready"]
