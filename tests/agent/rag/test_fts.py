from unicodedata import normalize

import pytest

from lms.agent.rag.fts import build_fts_query


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (
            "Mình chưa hiểu cách tìm ước chung lớn nhất của hai số…",
            "ước | chung | lớn | nhất | hai | số",
        ),
        (
            "Minh chua hieu cach tim uoc chung lon nhat cua hai so...",
            "uoc | chung | lon | nhat | hai | so",
        ),
        (normalize("NFD", "Ước, ƯỚC | !chung & 2"), "ước | chung | 2"),
        ("   ? - | !", ""),
        ("Em chưa hiểu", "em | chưa | hiểu"),
        ("Số không", "số | không"),
    ],
)
def test_build_fts_query(query: str, expected: str) -> None:
    assert build_fts_query(query) == expected


def test_build_fts_query_bounds_the_number_of_unique_terms() -> None:
    query = " ".join(f"số{i}" for i in range(50))
    assert build_fts_query(query).split(" | ") == [f"số{i}" for i in range(32)]
