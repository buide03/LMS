"""Resolve the local figure references used by the content pipeline."""

import re
from pathlib import Path
from urllib.parse import unquote

IMAGE = re.compile(
    r"(?<!\\)!\[(?P<alt>(?:\\.|[^\]\\])*)\]"
    r"\(\s*(?P<path><[^>\n]+>|[^\s()]+?)(?:\s+\"[^\"]*\")?\s*\)"
)


class ExportError(ValueError):
    """The reviewed content could not be exported."""


class LessonAssets:
    def __init__(self, work: Path, lesson_dir: Path) -> None:
        self.work = work.resolve()
        self.lesson_dir = lesson_dir
        self.files: dict[str, bytes] = {}

    def add(self, reference: str) -> str:
        relative = Path(unquote(reference.removeprefix("<").removesuffix(">")))
        if len(relative.parts) == 1:
            relative = Path("assets") / relative
        if len(relative.parts) != 2 or relative.parts[0] not in {"assets", "figures"}:
            raise ExportError(f"Đường dẫn hình không hợp lệ: {reference}.")

        folder = self.lesson_dir if relative.parts[0] == "assets" else self.work
        source = (folder / relative).resolve()
        if relative.name == ".." or not source.is_relative_to(self.work):
            raise ExportError(f"Đường dẫn hình không hợp lệ: {reference}.")
        try:
            contents = source.read_bytes()
        except FileNotFoundError as exc:
            raise ExportError(f"Không tìm thấy hình {reference}.") from exc
        name = relative.name
        if name in self.files and self.files[name] != contents:
            raise ExportError(f"Hai hình có cùng tên nhưng khác nội dung: {name}.")
        self.files[name] = contents
        return name

    def rewrite(self, markdown: str) -> tuple[str, list[str]]:
        used: dict[str, None] = {}

        def replace(match: re.Match[str]) -> str:
            name = self.add(match["path"])
            path = f"assets/{name}"
            used[path] = None
            target = f"<{path}>" if re.search(r"[\s()]", name) else path
            return f"![{match['alt']}]({target})"

        return IMAGE.sub(replace, markdown), list(used)
