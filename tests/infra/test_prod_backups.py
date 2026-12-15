import io
import tarfile
from subprocess import CalledProcessError

import pytest

from infra.prod import backups

DUMP_CONTENTS = b"PGDMP dummy PostgreSQL contents"
MOODLE_FILE = b"Moodle upload"


@pytest.fixture
def stack(tmp_path, monkeypatch):
    checkout_data = tmp_path / "data"
    checkout_data.mkdir()
    (checkout_data / "export").mkdir()
    (checkout_data / "export" / "lesson.json").write_bytes(b"lesson pack")
    monkeypatch.setattr(backups, "DATA", checkout_data)
    monkeypatch.setattr(backups, "BACKUPS", checkout_data / "backups")
    calls = []

    def compose(*args, stdin=None, stdout=None, private=False):
        calls.append(args)
        if args[0] == "ps":
            return b"postgres\nredis\nmoodle\nagent\ncaddy\nmoodle-cron\n"
        if args[-1] == backups.PG_DUMP:
            assert private
            stdout.write(DUMP_CONTENTS)
        if args[0] == "run" and args[-1] == ".":
            assert private
            contents = tarfile.TarInfo("./filedir/upload")
            contents.size = len(MOODLE_FILE)
            with tarfile.open(fileobj=stdout, mode="w:gz") as archive:
                archive.addfile(contents, io.BytesIO(MOODLE_FILE))
        if args[-1] in ("--file=/dev/null", backups.PG_RESTORE):
            assert private
            assert stdin.read() == DUMP_CONTENTS
        if args[-1] == backups.MOODLE_RESTORE:
            assert private
            with tarfile.open(fileobj=stdin, mode="r:gz") as archive:
                assert archive.extractfile(archive.next()).read() == MOODLE_FILE
        return b""

    monkeypatch.setattr(backups, "compose", compose)
    return checkout_data, calls, compose


def test_backup_and_restore_round_trip_with_compose_stub(stack):
    data, calls, _ = stack
    for day in range(1, 16):
        old = data / "backups" / f"200001{day:02d}T000000000000Z"
        old.mkdir(parents=True)

    snapshot = backups.backup()
    assert len(list(snapshot.parent.iterdir())) == 14
    assert {path.name for path in snapshot.iterdir()} == {
        *backups.PAYLOADS,
        backups.MANIFEST,
    }
    assert calls[1][:2] == ("stop", "--timeout")
    assert calls[4] == ("start", *backups.RUNTIME)
    backups.verify(snapshot)

    (data / "export" / "lesson.json").write_bytes(b"new lesson pack")
    (data / "export" / "extra.json").touch()
    calls.clear()
    backups.restore(snapshot)

    assert (data / "export" / "lesson.json").read_bytes() == b"lesson pack"
    assert not (data / "export" / "extra.json").exists()
    assert calls[1][-2:] == ("pg_restore", "--file=/dev/null")
    assert calls[2][0] == "stop"
    assert calls[3][-1] == backups.PG_RESTORE
    assert calls[4][-1] == backups.MOODLE_RESTORE
    assert calls[5][-3:] == ("-n", "1", "FLUSHDB")
    assert calls[-1] == ("up", "-d", "--wait", "caddy")


def test_restore_checks_integrity_before_contacting_compose(stack):
    _, calls, _ = stack
    snapshot = backups.backup()
    (snapshot / backups.EXPORT).write_bytes(b"damaged export")
    calls.clear()

    with pytest.raises(ValueError):
        backups.restore(snapshot)
    assert not calls


def test_failed_backup_restarts_services_without_publishing(stack, monkeypatch):
    data, calls, compose = stack

    def failing_compose(*args, **kwargs):
        if args[-1] == backups.PG_DUMP:
            raise CalledProcessError(1, args)
        return compose(*args, **kwargs)

    monkeypatch.setattr(backups, "compose", failing_compose)
    with pytest.raises(CalledProcessError):
        backups.backup()
    assert calls[-1] == ("start", *backups.RUNTIME)
    assert not list((data / "backups").iterdir())


def test_failed_restore_keeps_public_services_stopped(stack, monkeypatch):
    _, calls, compose = stack
    snapshot = backups.backup()
    calls.clear()

    def failing_compose(*args, **kwargs):
        if args[-1] == backups.PG_RESTORE:
            raise CalledProcessError(1, args)
        return compose(*args, **kwargs)

    monkeypatch.setattr(backups, "compose", failing_compose)
    with pytest.raises(CalledProcessError):
        backups.restore(snapshot)
    assert calls[-1][0] == "stop"
    assert "caddy" in calls[-1]


@pytest.mark.parametrize("entry_name", ["export/../../out", "/outside", "elsewhere"])
def test_export_archive_refuses_entries_outside_export(tmp_path, entry_name):
    path = tmp_path / "export.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        directory = tarfile.TarInfo("export")
        directory.type = tarfile.DIRTYPE
        archive.addfile(directory)
        archive.addfile(tarfile.TarInfo(entry_name))

    with pytest.raises(ValueError):
        backups.verify_archive(path, "export")
