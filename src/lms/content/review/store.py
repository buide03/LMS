"""Persist review snapshots and their audit history in SQLite."""

import json
import sqlite3
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal, cast, get_args

from lms.content.ocr import OCRArtifact
from lms.content.review.loader import ItemType, Payload, ReviewSources, lessons, page_id
from lms.content.schemas import BookTree, KcProposal, QuestionItem

DecisionStatus = Literal["draft", "approved", "rejected"]
Status = Literal[DecisionStatus, "stale"]
SCHEMAS = {
    "page": OCRArtifact,
    "lesson_tree": BookTree,
    "kc_set": KcProposal,
    "question": QuestionItem,
}
FIELDS = (
    "item_type, item_id, status, payload_json, reviewer, updated_at, note, "
    "answer_checked, source_hash"
)
REVIEW_COLUMNS = """
    item_type TEXT NOT NULL CHECK (item_type IN ('page', 'lesson_tree', 'kc_set', 'question')),
    item_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'approved', 'rejected')),
    payload_json TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    note TEXT NOT NULL,
    answer_checked INTEGER NOT NULL CHECK (answer_checked IN (0, 1)),
    source_hash TEXT
"""


class ReviewError(ValueError):
    """A review change violates an item or approval rule."""


@dataclass(frozen=True)
class ReviewItem:
    item_type: ItemType
    item_id: str
    status: Status
    payload_json: str
    reviewer: str
    updated_at: str
    note: str
    answer_checked: bool
    source_hash: str | None

    @property
    def payload(self) -> Payload:
        return SCHEMAS[self.item_type].model_validate_json(self.payload_json)


@dataclass(frozen=True)
class BackfillResult:
    by_type: Counter[ItemType]
    missing_source: int
    already_hashed: int


def requires_answer_check(question: QuestionItem) -> bool:
    return question.answer_source == "ai_generated" or question.needs_verification


def _item_from_row(row: tuple) -> ReviewItem:
    return ReviewItem(*row[:-2], bool(row[-2]), row[-1])


def _source_hash(source: Payload | None) -> str:
    value = source.model_dump(mode="json") if source is not None else None
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return sha256(encoded.encode("utf-8")).hexdigest()


def _has_source_hash(db: sqlite3.Connection, table: str) -> bool:
    return any(
        row[1] == "source_hash" for row in db.execute(f"PRAGMA table_info({table})")
    )


def _ensure_source_hash_columns(db: sqlite3.Connection) -> None:
    for table in ("review_item", "review_history"):
        if not _has_source_hash(db, table):
            db.execute(f"ALTER TABLE {table} ADD COLUMN source_hash TEXT")


class ReviewStore:
    def __init__(self, path: Path, sources: ReviewSources) -> None:
        self.path = path
        self.sources = sources
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                f"CREATE TABLE IF NOT EXISTS review_item ({REVIEW_COLUMNS},"
                " PRIMARY KEY (item_type, item_id))"
            )
            db.execute(
                f"CREATE TABLE IF NOT EXISTS review_history ({REVIEW_COLUMNS},"
                " id INTEGER PRIMARY KEY)"
            )
            _ensure_source_hash_columns(db)
            db.execute(
                "CREATE INDEX IF NOT EXISTS review_history_item"
                " ON review_history (item_type, item_id)"
            )

    def items(self) -> dict[tuple[ItemType, str], ReviewItem]:
        with closing(sqlite3.connect(self.path)) as db:
            items = map(_item_from_row, db.execute(f"SELECT {FIELDS} FROM review_item"))
            return {
                (item.item_type, item.item_id): self._current_decision(item)
                for item in items
            }

    @contextmanager
    def locked_snapshot(self) -> Iterator[dict[tuple[ItemType, str], ReviewItem]]:
        """Keep approvals and other exports from changing during publication."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield self.items()

    def get(self, item_type: ItemType, item_id: str) -> ReviewItem | None:
        with closing(sqlite3.connect(self.path)) as db:
            item = self._get(db, item_type, item_id)
        return self._current_decision(item) if item else None

    def source_hash(self, item_type: ItemType, item_id: str) -> str:
        return _source_hash(self.sources.generated.get((item_type, item_id)))

    @staticmethod
    def backfill_source_hashes(
        path: Path, sources: ReviewSources, *, dry_run: bool = False
    ) -> BackfillResult:
        """Attach current source hashes to legacy decisions and audit each change."""
        book_id = sources.book_id
        mode = "ro" if dry_run else "rw"
        by_type: Counter[ItemType] = Counter()
        missing_source = already_hashed = 0
        candidates: list[tuple[ItemType, str]] = []
        with (
            closing(
                sqlite3.connect(f"{path.absolute().as_uri()}?mode={mode}", uri=True)
            ) as db,
            db,
        ):
            db.execute("BEGIN" if dry_run else "BEGIN IMMEDIATE")
            has_hash = (
                "source_hash IS NOT NULL"
                if _has_source_hash(db, "review_item")
                else "0"
            )
            rows = db.execute(
                f"SELECT item_type, item_id, {has_hash} FROM review_item"
                " WHERE substr(item_id, 1, ?) = ? ||"
                " CASE WHEN item_type = 'page' THEN ':' ELSE '.' END",
                (len(book_id) + 1, book_id),
            )
            for item_type, item_id, already_set in rows:
                key = (item_type, item_id)
                if already_set:
                    already_hashed += 1
                elif key not in sources.generated:
                    missing_source += 1
                else:
                    candidates.append(key)
                    by_type[item_type] += 1

            if candidates and not dry_run:
                _ensure_source_hash_columns(db)
                timestamp = datetime.now(UTC).isoformat()
                for key in candidates:
                    db.execute(
                        "UPDATE review_item SET source_hash = ?"
                        " WHERE item_type = ? AND item_id = ?",
                        (_source_hash(sources.generated[key]), *key),
                    )
                    db.execute(
                        f"INSERT INTO review_history ({FIELDS})"
                        " SELECT item_type, item_id, status, payload_json, ?, ?, ?,"
                        " answer_checked, source_hash FROM review_item"
                        " WHERE item_type = ? AND item_id = ?",
                        (
                            "system:backfill",
                            timestamp,
                            "Gắn hash nguồn cho bản duyệt trước #56",
                            *key,
                        ),
                    )

        return BackfillResult(by_type, missing_source, already_hashed)

    def _current_decision(self, item: ReviewItem) -> ReviewItem:
        if item.source_hash == self.source_hash(item.item_type, item.item_id):
            return item
        return replace(item, status="stale", answer_checked=False)

    @staticmethod
    def _get(
        db: sqlite3.Connection, item_type: ItemType, item_id: str
    ) -> ReviewItem | None:
        row = db.execute(
            f"SELECT {FIELDS} FROM review_item WHERE item_type = ? AND item_id = ?",
            (item_type, item_id),
        ).fetchone()
        return _item_from_row(row) if row else None

    def history(self, item_type: ItemType, item_id: str) -> list[ReviewItem]:
        with closing(sqlite3.connect(self.path)) as db:
            return [
                _item_from_row(row)
                for row in db.execute(
                    f"SELECT {FIELDS} FROM review_history"
                    " WHERE item_type = ? AND item_id = ? ORDER BY id",
                    (item_type, item_id),
                )
            ]

    def effective(
        self,
        item_type: ItemType,
        item_id: str,
        *,
        snapshot: Mapping[tuple[ItemType, str], ReviewItem] | None = None,
    ) -> Payload | None:
        item = (
            self.get(item_type, item_id)
            if snapshot is None
            else snapshot.get((item_type, item_id))
        )
        if item and self._current_decision(item).status != "stale":
            return item.payload
        original = self.sources.generated.get((item_type, item_id))
        return original.model_copy(deep=True) if original is not None else None

    def approve(
        self,
        item_type: ItemType,
        item_id: str,
        *,
        reviewer: str,
        payload: Payload | dict | None = None,
        note: str = "",
        answer_checked: bool = False,
    ) -> ReviewItem:
        return self.save(
            item_type,
            item_id,
            "approved",
            reviewer=reviewer,
            payload=payload,
            note=note,
            answer_checked=answer_checked,
        )

    def save(
        self,
        item_type: ItemType,
        item_id: str,
        status: DecisionStatus,
        *,
        reviewer: str,
        payload: Payload | dict | None = None,
        note: str = "",
        answer_checked: bool = False,
    ) -> ReviewItem:
        if item_type not in SCHEMAS or status not in get_args(DecisionStatus):
            raise ReviewError("Loại nội dung hoặc trạng thái duyệt không hợp lệ.")
        reviewer = reviewer.strip()
        if status == "approved" and not reviewer:
            raise ReviewError("Hãy nhập tên người duyệt trước khi duyệt.")

        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = self._get(db, item_type, item_id)
            original = self.sources.generated.get((item_type, item_id))
            if original is None and (
                item_type != "kc_set"
                or ("lesson_tree", item_id) not in self.sources.generated
            ):
                raise ReviewError(f"Không tìm thấy nội dung cần duyệt: {item_id}.")
            source_hash = self.source_hash(item_type, item_id)
            baseline = (
                previous.payload
                if previous and previous.source_hash == source_hash
                else original
            )
            payload = payload if payload is not None else baseline
            if payload is None:
                raise ReviewError("Hãy nhập nội dung trước khi lưu.")
            schema = SCHEMAS[item_type]
            value = schema.model_validate(
                payload if isinstance(payload, dict) else payload.model_dump()
            )
            self._validate_identity(item_id, value, baseline)
            if (
                status == "approved"
                and isinstance(value, QuestionItem)
                and value.grading == "auto"
                and value.answer.kind == "none"
            ):
                raise ReviewError("Hãy nhập đáp án trước khi duyệt câu chấm tự động.")

            checked = (
                status == "approved"
                and item_type == "question"
                and answer_checked is True
            )
            if (
                status == "approved"
                and isinstance(value, QuestionItem)
                and (
                    requires_answer_check(value)
                    or requires_answer_check(cast(QuestionItem, original))
                )
                and not checked
            ):
                raise ReviewError("Hãy tích «Đã kiểm đáp án» trước khi duyệt câu hỏi.")

            payload_json = value.model_dump_json()
            if previous and (
                previous.status,
                previous.payload_json,
                previous.reviewer,
                previous.note,
                previous.answer_checked,
                previous.source_hash,
            ) == (status, payload_json, reviewer, note, checked, source_hash):
                return previous

            updated_at = datetime.now(UTC).isoformat()
            fields = (
                item_type,
                item_id,
                status,
                payload_json,
                reviewer,
                updated_at,
                note,
                checked,
                source_hash,
            )
            db.execute(
                f"INSERT INTO review_item ({FIELDS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (item_type, item_id) DO UPDATE SET"
                " status=excluded.status, payload_json=excluded.payload_json,"
                " reviewer=excluded.reviewer, updated_at=excluded.updated_at,"
                " note=excluded.note, answer_checked=excluded.answer_checked,"
                " source_hash=excluded.source_hash",
                fields,
            )
            db.execute(
                f"INSERT INTO review_history ({FIELDS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                fields,
            )
            return ReviewItem(*fields)

    def _validate_identity(
        self, item_id: str, value: Payload, baseline: Payload | None
    ) -> None:
        match value:
            case OCRArtifact():
                valid = item_id == page_id(self.sources.book_id, value.page_no)
            case BookTree():
                edited = lessons(value)
                generated = lessons(self.sources.tree)
                valid = (
                    value.book_id == self.sources.book_id
                    and [(lesson.lesson_id, lesson.lesson_type) for lesson in edited]
                    == [(lesson.lesson_id, lesson.lesson_type) for lesson in generated]
                    and all(
                        1 <= lesson.page_start <= lesson.page_end <= 9999
                        and len({section.anchor for section in lesson.sections})
                        == len(lesson.sections)
                        for lesson in edited
                    )
                )
            case KcProposal():
                valid = value.lesson_id == item_id and len(
                    {kc.code for kc in value.kcs}
                ) == len(value.kcs)
            case QuestionItem():
                source = cast(QuestionItem, baseline)
                provenance_valid = value.answer_source == source.answer_source or (
                    source.answer_source in {"none", "ai_generated"}
                    and value.answer_source == "teacher_review"
                )
                valid = (
                    value.question_id == item_id
                    and value.lesson_id == source.lesson_id
                    and provenance_valid
                    and value.needs_verification == source.needs_verification
                )
        if not valid:
            raise ReviewError(
                "Mã nội dung, dữ liệu nguồn hoặc ranh giới trang không hợp lệ."
            )
