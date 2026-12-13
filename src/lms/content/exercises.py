"""Preserve numbered worksheet problems and their printed difficulty groups."""

import re
import unicodedata
from dataclasses import dataclass, field

from lms.content.schemas import Block, Difficulty

GROUPS: dict[str, Difficulty] = {
    "cơ bản": "easy",
    "vận dụng": "medium",
    "thử thách": "hard",
    "lập luận": "hard",
}
GROUP = re.compile(
    r"^(cơ\s+bản|vận\s+dụng|thử\s+thách(?:\s*[/／]\s*lập\s+luận)?|lập\s+luận)"
    r"(?=$|[\s:.–—-])",
    re.IGNORECASE,
)
NUMBER = re.compile(r"^(?:\*\*|__)?([0-9]{2,3})\.(?:\*\*|__)?(?![0-9])\s*")
NAMED = re.compile(r"^(\*\*|__)(.+?)\1(?:\s|$)")
FORM_LINE = re.compile(r"^(?:họ\s+(?:và\s+)?tên|lớp)\s*:", re.IGNORECASE)
DOTTED_LINE = re.compile(r"(?:[.·\s]{3,}|[.…·\s]*…[.…·\s]*)")


def worksheet_filler(line: str) -> bool:
    plain = _plain(line).strip("$").strip()
    plain = plain.replace(r"\ldots", "…").replace(r"\cdots", "…")
    return bool(FORM_LINE.match(plain) or DOTTED_LINE.fullmatch(plain))


@dataclass
class Exercise:
    label: str
    difficulty: Difficulty
    block_ids: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)

    def add(self, block_id: str, line: str = "") -> None:
        if block_id not in self.block_ids:
            self.block_ids.append(block_id)
        if line:
            self.lines.append(line)


def _plain(line: str) -> str:
    line = re.sub(r"^#{1,6}\s+", "", line.strip())
    return re.sub(r"\*\*|__", "", line).strip()


def _group_heading(line: str) -> tuple[Difficulty, str] | None:
    plain = _plain(unicodedata.normalize("NFC", line).replace("\u200b", " "))
    if match := GROUP.match(plain):
        tail = re.sub(r"^[\s:.–—-]+", "", plain[match.end() :])
        if not tail or NUMBER.match(tail):
            label = re.split(r"[/／]", match[1], maxsplit=1)[0]
            return GROUPS[" ".join(label.casefold().split())], tail
    return None


def worksheet_exercises(blocks: dict[str, Block]) -> list[Exercise]:
    """Scan the lesson in reading order, retaining one item per printed problem."""
    exercises = []
    current = None
    difficulty: Difficulty = "easy"
    for block in blocks.values():
        if block.kind == "figure":
            if current is not None:
                current.add(block.id)
            continue
        label = _plain(block.label or "")
        lines = block.text_md.splitlines()
        if (group := _group_heading(label)) and not group[1]:
            difficulty = group[0]
            current = None
        elif (
            block.kind == "exercise"
            and NUMBER.fullmatch(label)
            and lines
            and not NUMBER.match(_plain(lines[0]))
        ):
            lines[0] = f"{label} {lines[0]}"
        for index, raw in enumerate(lines):
            line = re.sub(r"^#{1,6}\s+", "", raw.strip())
            plain = _plain(line)
            if not plain or worksheet_filler(plain):
                continue
            if group := _group_heading(plain):
                difficulty, line = group
                current = None
                if not line:
                    continue
            if number := NUMBER.match(line):
                current = Exercise(f"{number[1]}.", difficulty)
                exercises.append(current)
                line = line[number.end() :]
            elif (
                (name := NAMED.match(line))
                and (block.kind == "exercise" or difficulty == "hard")
                and (index == 0 or name[2].endswith((".", "!", "?")))
                and (current is None or current.lines)
            ):
                current = Exercise(name[2], difficulty)
                exercises.append(current)
            if current is not None and not worksheet_filler(line):
                current.add(block.id, line)
    return exercises
