"""Compare warmed CPU rerank latency using the same corpus and candidate count."""

import argparse
import json
import math
import os
from pathlib import Path
from statistics import median
from time import perf_counter

from lms.agent.rag.rerank import DEFAULT_BGE_RERANKER_MODEL, BgeRerankerV2M3
from lms.core.config import get_settings

CORPUS = Path(__file__).with_name("corpus.json")
QUERY = "Mình chưa hiểu cách tìm ước chung lớn nhất của hai số."


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline", action="store_true", help="Run the pre-#77 scoring path"
    )
    parser.add_argument(
        "--candidates", type=int, default=get_settings().rag_rerank_candidates
    )
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument(
        "--passages",
        type=Path,
        help="Optional JSON array of representative chunk texts, in candidate order",
    )
    args = parser.parse_args()
    if args.passages is None:
        corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
        pool = [
            f"{section['title']}\n\n{section['content_md']}"
            for lesson in corpus
            for section in lesson["sections"]
        ]
    else:
        pool = json.loads(args.passages.read_text(encoding="utf-8"))
        if not isinstance(pool, list) or not all(
            isinstance(text, str) for text in pool
        ):
            parser.error("--passages must be a JSON array of chunk texts")
    if args.runs < 1 or not 1 <= args.candidates <= len(pool):
        parser.error("Use a positive run count and a candidate count within the corpus")
    passages = pool[: args.candidates]

    import torch

    if args.baseline:
        from sentence_transformers import CrossEncoder

        model = CrossEncoder(DEFAULT_BGE_RERANKER_MODEL, device="cpu")

        def score():
            return [
                float(value)
                for value in model.predict(
                    [(QUERY, passage) for passage in passages],
                    batch_size=16,
                    show_progress_bar=False,
                )
            ]

    else:
        reranker = BgeRerankerV2M3()

        def score():
            return reranker.score(QUERY, passages)

    score()
    elapsed = []
    for _ in range(args.runs):
        started = perf_counter()
        score()
        elapsed.append(round((perf_counter() - started) * 1000, 1))
    elapsed.sort()
    print(
        json.dumps(
            {
                "mode": "baseline" if args.baseline else "updated",
                "model": DEFAULT_BGE_RERANKER_MODEL,
                "logical_cpus": os.cpu_count(),
                "torch_threads": torch.get_num_threads(),
                "torch_version": torch.__version__,
                "candidates": args.candidates,
                "p50_ms": median(elapsed),
                "p95_ms": elapsed[math.ceil(0.95 * len(elapsed)) - 1],
                "max_ms": elapsed[-1],
                "samples_ms": elapsed,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
