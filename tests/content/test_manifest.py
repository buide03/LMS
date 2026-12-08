from pathlib import Path

import pytest

from lms.content.manifest import Manifest, ManifestError, read_manifest, write_manifest


def test_manifest_write_is_atomic_on_rename_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "work" / "manifest.json"
    original = Manifest(book_id="fixture", page_count=1)
    write_manifest(path, original)

    def fail_replace(self: Path, target: Path) -> None:
        assert target == path
        assert self.parent == path.parent
        raise PermissionError("synthetic interruption")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(PermissionError):
        write_manifest(path, Manifest(book_id="fixture", page_count=3))

    assert read_manifest(path, "fixture") == original
    assert list(path.parent.iterdir()) == [path]


def test_read_manifest_rejects_invalid_data_and_wrong_book(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    assert read_manifest(path, "fixture") is None
    path.write_text("invalid", encoding="utf-8")
    with pytest.raises(ManifestError, match="Manifest không hợp lệ"):
        read_manifest(path, "fixture")
    write_manifest(path, Manifest(book_id="other", page_count=3))
    with pytest.raises(ManifestError, match="Manifest không thuộc sách fixture"):
        read_manifest(path, "fixture")
