import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from lms.content import latex_cache
from lms.content.cli import app
from lms.content.latex import LatexRepair

CASES = [
    ("Ta có $\x00\\frac{132}{180}", r"Ta có $\frac{132}{180}", True),
    (" chia hai vế cho $\x00\\pi r^2$", r" chia hai vế cho $\pi r^2$", True),
    (" chia hai vế cho $\x1b[?]$", " chia hai vế cho $[?]$", True),
    (
        "(5x-8)^\x0b=5\\cdot16-8=72^\x0b,",
        r"(5x-8)^\circ=5\cdot16-8=72^\circ,",
        False,
    ),
    (
        "là $x^\x0circ$ thì góc còn lại là $(x+18)^\x0circ$",
        r"là $x^\circ$ thì góc còn lại là $(x+18)^\circ$",
        False,
    ),
    ("$3\x08and x=90^\\circ$", r"$3and x=90^\circ$", True),
]


def write_json(path: Path, value: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def read_json(path: Path):
    return json.loads(path.read_bytes())


def test_repair_command_recovers_and_flags_reported_ontap_cases(
    data_root, catalog_entry
):
    book_id = catalog_entry["book_id"]
    (data_root / "raw" / catalog_entry["file"]).unlink()
    (data_root / "raw" / "books.yaml").write_text(
        yaml.safe_dump(
            [
                {**catalog_entry, "kind": "theory"},
                {
                    **catalog_entry,
                    "book_id": "synthetic-exercises",
                    "kind": "exercises",
                    "pair": book_id,
                },
            ]
        ),
        encoding="utf-8",
    )
    work = data_root / "work" / book_id
    lesson = f"{book_id}.C1.L1"
    questions = write_json(
        work / "questions" / f"{lesson}.json",
        [
            {
                "question_id": str(index),
                "solution_md": broken,
                "needs_verification": False,
            }
            for index, (broken, _, _) in enumerate(CASES)
        ]
        + [
            {
                "question_id": "check-only",
                "solution_md": r"$90^\circ$",
                "needs_verification": False,
            }
        ],
    )
    check = write_json(
        work / "questions" / f"{lesson}.check.json",
        [
            {
                "question_id": "0",
                "second_answer": "132",
                "agree": True,
                "method": "exact",
            },
            {
                "question_id": "3",
                "second_answer": "$72^\x0b$",
                "agree": True,
                "method": "normalized",
            },
            {
                "question_id": "check-only",
                "second_answer": CASES[-1][0],
                "agree": True,
                "method": "llm",
            },
        ],
    )
    kc = write_json(
        work / "kc" / f"{lesson}.json",
        {
            "lesson_id": lesson,
            "kcs": [
                {"code": "K1", "description": "$\x0corall x$"},
                {"code": "K2", "name": "\x1b[?]"},
            ],
        },
    )
    other_book = write_json(
        data_root / "work/other/questions/other.json", [{"solution_md": CASES[0][0]}]
    )
    args = ["repair-latex", "--book", "synthetic-exercises"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.exception
    assert "khôi phục 6 chỗ, xóa 6 ký tự và đánh dấu 6 mục" in result.stdout
    rows = read_json(questions)
    assert [(row["solution_md"], row["needs_verification"]) for row in rows] == [
        (expected, flagged) for _, expected, flagged in CASES
    ] + [(r"$90^\circ$", True)]
    assert read_json(check) == [
        {"question_id": "0", "second_answer": "132", "agree": None, "method": "exact"},
        {
            "question_id": "3",
            "second_answer": r"$72^\circ$",
            "agree": True,
            "method": "normalized",
        },
        {
            "question_id": "check-only",
            "second_answer": CASES[-1][1],
            "agree": None,
            "method": "llm",
        },
    ]
    assert read_json(kc)["kcs"] == [
        {"code": "K1", "description": r"$\forall x$"},
        {"code": "K2", "name": "[?]"},
    ]
    assert read_json(other_book) == [{"solution_md": CASES[0][0]}]
    warnings = work / "latex_warnings.json"
    assert read_json(warnings) == {
        artifact.relative_to(work).as_posix(): [
            {
                "item_id": item,
                "reason": "latex_unrecoverable",
                "needs_verification": True,
            }
            for item in ids
        ]
        for artifact, ids in (
            (questions, ["0", "1", "2", "5"]),
            (check, ["check-only"]),
            (kc, ["K2"]),
        )
    }

    files = (questions, check, kc, warnings)
    before = [(path.read_bytes(), path.stat().st_mtime_ns) for path in files]
    again = CliRunner().invoke(app, args)
    assert again.exit_code == 0, again.exception
    assert "khôi phục 0 chỗ, xóa 0 ký tự và đánh dấu 0 mục" in again.stdout
    assert [(path.read_bytes(), path.stat().st_mtime_ns) for path in files] == before


def test_restore_allowlisted_commands_and_keep_markdown_whitespace():
    text = "a)\r\n\t$a$\ne) $\frac\forall\vec\beta\bar\begin\box\bf\alpha\approx$"
    expected = (
        "a)\r\n\t$a$\ne) " + r"$\frac\forall\vec\beta\bar\begin\box\bf\alpha\approx$"
    )
    repair = LatexRepair()
    assert repair.repair(text) == expected
    assert (repair.restored, repair.removed) == (10, 0)


def test_invalid_artifact_leaves_cache_intact(data_root, catalog_entry):
    book = catalog_entry["book_id"]
    work = data_root / "work" / book
    path = write_json(
        work / "kc/test.json",
        {"lesson_id": "test", "kcs": [{"code": "K1", "name": "\x00x"}]},
    )
    broken = work / "questions/test.json"
    broken.parent.mkdir()
    broken.write_bytes(b"[{")
    before = path.read_bytes()

    result = CliRunner().invoke(app, ["repair-latex", "--book", book])
    assert result.exit_code == 1
    assert "Tệp cache không hợp lệ" in result.stderr
    assert path.read_bytes() == before
    assert not (work / "latex_warnings.json").exists()


def test_repair_can_resume_after_write_failure(data_root, catalog_entry, monkeypatch):
    book = catalog_entry["book_id"]
    work = data_root / "work" / book
    question = write_json(
        work / "questions/test.json", [{"question_id": "Q1", "solution_md": "\x00x"}]
    )
    check = write_json(
        work / "questions/test.check.json",
        [{"question_id": "Q1", "second_answer": "x", "agree": True}],
    )
    write_atomic = latex_cache.write_atomic

    def fail_on_question(path: Path, contents: bytes) -> None:
        if path == question:
            raise PermissionError("simulated write failure")
        write_atomic(path, contents)

    args = ["repair-latex", "--book", book]
    with monkeypatch.context() as patch:
        patch.setattr(latex_cache, "write_atomic", fail_on_question)
        result = CliRunner().invoke(app, args)
    assert result.exit_code == 1
    assert "Không thể đọc hoặc ghi cache" in result.stderr
    assert read_json(question)[0]["solution_md"] == "\x00x"
    assert read_json(check)[0]["agree"] is None

    assert CliRunner().invoke(app, args).exit_code == 0
    assert read_json(question)[0]["needs_verification"] is True
    assert len(read_json(work / "latex_warnings.json")["questions/test.json"]) == 1
