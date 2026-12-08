"""Create synthetic artifacts for review tests and local screenshots."""

import argparse
import json
from pathlib import Path

import pymupdf

BOOK_ID = "demo-toan9"
LESSON_ID = f"{BOOK_ID}.C1.L1"
PRACTICE_ID = f"{BOOK_ID}.C1.P1"
CHAPTER_REVIEW_ID = f"{BOOK_ID}.C1.R"
EXPERIENTIAL_ID = f"{BOOK_ID}.X1"
SECTION = "c1-l1-s1"
KC_CODE = "G9.C1.L1.K1"
CASES = r"$$\begin{cases} x+y=5 \\ x-y=1 \end{cases}$$"


def _write(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _question(
    lesson_id: str, number: int, page: int, source: str, verify: bool
) -> dict:
    return {
        "question_id": f"{lesson_id}.Q{number:03}",
        "group_id": None,
        "lesson_id": lesson_id,
        "source": {
            "kind": "exercise",
            "page_no": page,
            "block_ids": [f"p{page:04}-b01"],
            "label": f"Bài tập {number}",
        },
        "type": "short",
        "stem_md": f"Giải hệ phương trình sau.\n\n{CASES}",
        "choices": [],
        "answer": {"kind": "expression", "value": "(3; 2)", "tolerance": None},
        "solution_md": "Cộng hai phương trình để được $2x=6$. Thay $x=3$ để tìm $y=2$.",
        "answer_source": source,
        "needs_verification": verify,
        "kc_codes": [KC_CODE],
        "difficulty": "easy",
        "figure_assets": [],
    }


def create_review_demo(data_dir: Path, *, images: bool = False) -> Path:
    work = data_dir / "work" / BOOK_ID
    for page in range(1, 6):
        blocks = [
            {
                "id": f"p{page:04}-b{index:02}",
                "kind": kind,
                "heading_level": None,
                "label": None,
                "text_md": text,
                "alt_text": None,
                "bbox": None,
                "confidence": "low" if index == 2 else "high",
            }
            for index, (kind, text) in enumerate(
                [
                    (
                        "formula",
                        f"Giải hệ phương trình bằng phương pháp cộng đại số.\n\n{CASES}",
                    ),
                    ("paragraph", "Cộng từng vế để khử $y$. [?]"),
                    (
                        "exercise",
                        "Kiểm tra nghiệm bằng cách thay vào hai phương trình.",
                    ),
                ],
                1,
            )
        ]
        _write(
            work / "ocr" / f"p{page:04}.json",
            {
                "page_no": page,
                "page_type": "content",
                "printed_page_label": str(page),
                "continues_from_previous": False,
                "blocks": blocks,
                "notes": None,
                "source_sha256": "1" * 64,
                "prompt_sha": "2" * 64,
                "schema_sha": "3" * 64,
            },
        )

    entries = [
        (LESSON_ID, "Bài 1. Hệ phương trình", "lesson", 1, 2, SECTION),
        (PRACTICE_ID, "Luyện tập chung", "practice", 3, 3, "c1-p1-s1"),
        (CHAPTER_REVIEW_ID, "Bài tập cuối chương", "chapter_review", 4, 4, "c1-r-s1"),
        (EXPERIENTIAL_ID, "Thử nghiệm mô hình", "experiential", 5, 5, "x1-s1"),
    ]
    lesson_rows = []
    for ref, title, kind, start, end, anchor in entries:
        lesson_rows.append(
            {
                "lesson_id": ref,
                "lesson_no": 1,
                "title": title,
                "lesson_type": kind,
                "page_start": start,
                "page_end": end,
                "sections": [
                    {
                        "anchor": anchor,
                        "title": "Giải hệ phương trình",
                        "block_ids": [
                            f"p{page:04}-b{index:02}"
                            for page in range(start, end + 1)
                            for index in range(1, 4)
                        ],
                    }
                ],
            }
        )
        variants = (
            [
                ("ai_generated", True),
                ("book_answer_key", True),
                ("book_solution", False),
            ]
            if ref == LESSON_ID
            else [("book_solution", False)]
        )
        _write(
            work / "questions" / f"{ref}.json",
            [
                _question(ref, number, start, source, verify)
                for number, (source, verify) in enumerate(variants, start=1)
            ],
        )

    _write(
        work / "structure" / "tree.json",
        {
            "book_id": BOOK_ID,
            "grade": 9,
            "title": "Toán 9 · Dữ liệu minh họa",
            "chapters": [
                {
                    "chapter_no": 1,
                    "title": "Chương I. Hệ phương trình",
                    "strand": "algebra",
                    "lessons": lesson_rows[:3],
                },
                {
                    "chapter_no": 2,
                    "title": "Hoạt động trải nghiệm",
                    "strand": "experiential",
                    "lessons": lesson_rows[3:],
                },
            ],
        },
    )
    _write(
        work / "kc" / f"{LESSON_ID}.json",
        {
            "lesson_id": LESSON_ID,
            "kcs": [
                {
                    "code": KC_CODE,
                    "name": "Khử một ẩn bằng phép cộng",
                    "description": "Cộng theo từng vế để khử một ẩn có hệ số đối nhau.",
                    "section_anchors": [SECTION],
                    "prerequisites": [],
                    "common_mistakes": ["Quên cộng vế phải."],
                    "example_block_ids": ["p0001-b01"],
                }
            ],
            "goal_coverage": [{"goal_index": 1, "kc_codes": [KC_CODE]}],
        },
    )
    _write(
        work / "qa" / "report.json",
        [
            {
                "page_no": 1,
                "block_id": "p0001-b02",
                "check": "low_confidence",
                "severity": "warn",
                "message": "Cần đối chiếu OCR. Trích đoạn: Cộng từng vế để khử $y$. [?]",
            },
            {
                "page_no": 2,
                "block_id": "p0002-b02",
                "check": "latex_parse",
                "severity": "error",
                "message": "Kiểm tra lại công thức. Trích đoạn: Cộng từng vế để khử $y$. [?]",
            },
            {
                "page_no": 3,
                "block_id": "p0003-b02",
                "check": "low_confidence",
                "severity": "warn",
                "message": "Cần đối chiếu OCR. Trích đoạn: Cộng từng vế để khử $y$. [?]",
            },
        ],
    )
    if images:
        _render_images(work)
    return work


def _render_images(work: Path) -> None:
    output = work / "pages"
    output.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as document:
        for number in range(1, 6):
            page = document.new_page(width=440, height=506)
            page.draw_rect(
                pymupdf.Rect(0, 0, 440, 506), fill=(0.98, 0.97, 0.94), color=None
            )
            page.draw_rect(
                pymupdf.Rect(38, 36, 402, 43), fill=(0.15, 0.38, 0.39), color=None
            )
            page.insert_text((38, 69), "TOAN 9 / DU LIEU MINH HOA", fontsize=12)
            page.insert_text((38, 131), "He phuong trinh", fontsize=28)
            page.insert_text(
                (38, 177), "Giai bang phuong phap cong dai so.", fontsize=14
            )
            page.insert_text((76, 235), "x + y = 5\nx - y = 1", fontsize=24)
            page.insert_text((38, 325), "Cong theo tung ve de khu y.", fontsize=14)
            page.insert_text(
                (38, 350), "Kiem tra nghiem trong ca hai phuong trinh.", fontsize=14
            )
            page.insert_text((38, 462), f"TRANG MINH HOA {number}", fontsize=11)
            page.get_pixmap(matrix=pymupdf.Matrix(2, 2)).save(
                output / f"p{number:04}.png"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    create_review_demo(args.output, images=True)
