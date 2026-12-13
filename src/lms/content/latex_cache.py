"""Repair published question and KC artifacts without regenerating their content."""

import json
from collections import defaultdict
from pathlib import Path

from pydantic import TypeAdapter

from lms.content.books import BookConfig
from lms.content.latex import JsonValue, LatexRepair, repair_kc_proposal
from lms.content.manifest import LatexWarning, write_atomic
from lms.content.pages import _lock_book, book_manifest_path

WARNINGS = TypeAdapter(dict[str, list[LatexWarning]])


class LatexCacheError(Exception):
    """A stored artifact or the repair warnings could not be read."""


def _repair_questions(
    value: JsonValue, repair: LatexRepair, flagged: set[str]
) -> list[dict[str, JsonValue]]:
    if not isinstance(value, list):
        raise TypeError("Invalid question list")
    items = []
    for item in value:
        if not isinstance(item, dict) or not isinstance(
            question_id := item.get("question_id"), str
        ):
            raise TypeError("Invalid question item")
        before = repair.removed
        items.append(repair.repair(item))
        if repair.removed > before:
            flagged.add(question_id)
    return items


def repair_cached_latex(book: BookConfig, data_dir: Path) -> tuple[int, int, int]:
    """Repair one book and report commands restored, controls removed and entries flagged."""
    work = book_manifest_path(data_dir, book.pair or book.book_id).parent
    if not work.is_dir():
        return 0, 0, 0
    repair = LatexRepair()
    warnings_path = work / "latex_warnings.json"
    with _lock_book(work):
        patches = {}
        flagged = defaultdict(set)
        review_by_lesson = defaultdict(set)
        try:
            warnings = WARNINGS.validate_json(warnings_path.read_bytes())
        except FileNotFoundError:
            warnings = {}
        except ValueError as exc:
            raise LatexCacheError(
                f"Tệp cảnh báo không hợp lệ: {warnings_path}"
            ) from exc

        for path in sorted((*work.glob("questions/*.json"), *work.glob("kc/*.json"))):
            artifact = path.relative_to(work).as_posix()
            try:
                original = json.loads(path.read_bytes())
                if path.parent.name == "kc":
                    if not isinstance(original, dict):
                        raise TypeError("Invalid KC proposal")
                    repaired, codes = repair_kc_proposal(original, repair)
                    flagged[artifact].update(codes)
                else:
                    repaired = _repair_questions(original, repair, flagged[artifact])
                    lesson = path.stem.removesuffix(".check")
                    review_by_lesson[lesson].update(flagged[artifact])
                    review_by_lesson[lesson].update(
                        entry.item_id for entry in warnings.get(artifact, [])
                    )
            except (TypeError, ValueError, RecursionError) as exc:
                raise LatexCacheError(f"Tệp cache không hợp lệ: {path}") from exc
            patches[path] = original, repaired

        marked = sum(len(items) for items in flagged.values())
        updated_warnings = False
        for artifact, items in flagged.items():
            missing = items - {entry.item_id for entry in warnings.get(artifact, [])}
            if missing:
                warnings.setdefault(artifact, []).extend(
                    LatexWarning(item_id=item_id) for item_id in sorted(missing)
                )
                updated_warnings = True
        if updated_warnings:
            # Persist review flags before removing evidence from any artifact.
            write_atomic(warnings_path, WARNINGS.dump_json(warnings, indent=2) + b"\n")

        for path, (original, repaired) in patches.items():
            if isinstance(repaired, list):
                review_ids = review_by_lesson[path.stem.removesuffix(".check")]
                for item in repaired:
                    if item["question_id"] in review_ids:
                        if path.name.endswith(".check.json"):
                            item["agree"] = None
                        else:
                            item["needs_verification"] = True
            if repaired != original:
                contents = json.dumps(repaired, ensure_ascii=False, indent=2) + "\n"
                write_atomic(path, contents.encode("utf-8"))
    return repair.restored, repair.removed, marked
