"""Publish synthetic eval results through the Phoenix 22.1.0 REST API."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from subprocess import SubprocessError, run
from uuid import UUID, uuid4

import httpx

from evals.rag.rag_eval import RagQueryResult
from evals.tutor.cases import Case
from evals.tutor.tutor_eval import (
    _TASKS,
    TutorExperimentData,
    TutorReport,
    _task_provider,
)
from lms.agent.tutor.trace_payload import redact_payload_text
from lms.core.config import Settings


@dataclass(frozen=True)
class Example:
    case_id: str
    input: dict
    expected: dict
    split: str
    category: str


@dataclass(frozen=True)
class Evaluation:
    name: str
    score: float
    annotator_kind: str = "CODE"
    explanation: str | None = None
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Run:
    case_id: str
    output: dict
    started_at: datetime
    ended_at: datetime
    evaluations: list[Evaluation]
    trace_id: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class Experiment:
    suite: str
    examples: list[Example]
    runs: list[Run]
    live: bool
    repeat: int
    task_models: dict
    split: str | None = None


def _redact(value):
    if isinstance(value, dict):
        return {_redact(key): _redact(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        return redact_payload_text(value)
    if type(value) is int:
        text = redact_payload_text(str(value))
        return value if text == str(value) else text
    return value


def _tutor_example(case: Case) -> Example:
    return Example(
        case_id=case.id,
        input={
            "student_message": case.student_message,
            "session_state": case.session_state.model_dump(mode="json"),
        },
        expected=case.expected.model_dump(mode="json"),
        category=case.category,
        split=case.split,
    )


def tutor_experiment(
    settings: Settings,
    data: TutorExperimentData,
    report: TutorReport,
    *,
    live: bool,
    repeat: int,
) -> Experiment:
    runs = []
    for result, (started_at, ended_at) in zip(
        report.cases, data.run_times, strict=True
    ):
        evaluations = [
            Evaluation("pass", int(result.passed)),
            Evaluation("leaks_answer", int(result.answer_leak)),
            Evaluation(
                "failure_rules",
                len(result.failures),
                explanation=", ".join(result.failures) or None,
                metadata={"failures": result.failures},
            ),
        ]
        if verdict := result.verdict:
            evaluations.append(
                Evaluation(
                    "score_1_5",
                    verdict.score_1_5,
                    annotator_kind="LLM",
                    explanation=verdict.reason,
                )
            )
        runs.append(
            Run(
                case_id=result.id,
                output={"reply": result.reply},
                started_at=started_at,
                ended_at=ended_at,
                evaluations=evaluations,
                trace_id=UUID(result.trace_id).hex if result.trace_id else None,
                error=result.error,
            )
        )

    task_models = {}
    for task in _TASKS:
        provider = _task_provider(settings, task)
        task_models[task] = {
            "provider": provider,
            "model": getattr(settings, f"{provider}_model"),
        }
    return Experiment(
        "tutor",
        [_tutor_example(case) for case in data.cases],
        runs,
        live,
        repeat,
        task_models,
        split=None if report.split == "all" else report.split,
    )


def rag_experiment(queries: list[RagQueryResult], *, live: bool) -> Experiment:
    examples = []
    runs = []
    for query in queries:
        case_id = f"{query.lesson_id}#{query.anchor}"
        examples.append(
            Example(
                case_id=case_id,
                input={"query": query.query},
                expected={"lesson_id": query.lesson_id, "anchor": query.anchor},
                category="retrieval",
                split="synthetic",
            )
        )
        evaluations = []
        for mode, rank in (("fts", query.fts_rank), ("hybrid", query.hybrid_rank)):
            evaluations.extend(
                [
                    Evaluation(f"{mode}_hit@5", int(1 <= rank <= 5)),
                    Evaluation(f"{mode}_reciprocal_rank", 1 / rank if rank else 0),
                ]
            )
        runs.append(
            Run(
                case_id=case_id,
                output={
                    f"{mode}_anchors": [
                        {"lesson_id": lesson_id, "anchor": anchor}
                        for lesson_id, anchor in anchors
                    ]
                    for mode, anchors in (
                        ("fts", query.fts_anchors),
                        ("hybrid", query.hybrid_anchors),
                    )
                },
                started_at=query.started_at,
                ended_at=query.ended_at,
                evaluations=evaluations,
            )
        )
    return Experiment(
        "rag",
        examples,
        runs,
        live,
        1,
        {
            "embedding": {"provider": "fixture", "model": "FakeEmbedder"},
            "reranking": {"provider": "fixture", "model": "FakeReranker"},
        },
    )


def _git(*args: str) -> str:
    try:
        return (
            run(
                ["git", *args],
                cwd=Path(__file__).resolve().parent.parent,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                check=True,
                timeout=2,
            ).stdout.strip()
            or "unknown"
        )
    except (OSError, SubprocessError):
        return "unknown"


def _post(client: httpx.Client, path: str, payload: dict, **kwargs) -> httpx.Response:
    return client.post(path, json=payload, **kwargs).raise_for_status()


def _example_id(case_id: str) -> str:
    return f"lms:{redact_payload_text(case_id)}"


def _upload_experiment(client: httpx.Client, experiment: Experiment) -> str:
    # Phoenix diffs a complete snapshot by external IDs and reuses an unchanged version.
    examples = experiment.examples
    dataset = _post(
        client,
        "v1/datasets/upload",
        {
            "action": "update",
            "name": f"lms-{experiment.suite}-eval",
            "example_ids": [_example_id(example.case_id) for example in examples],
            "inputs": [_redact(example.input) for example in examples],
            "outputs": [_redact(example.expected) for example in examples],
            "metadata": [
                _redact(
                    {
                        "case_id": example.case_id,
                        "category": example.category,
                        "split": example.split,
                    }
                )
                for example in examples
            ],
            "splits": [example.split for example in examples],
        },
        params={"sync": "true"},
    ).json()["data"]
    dataset_id, version_id = dataset["dataset_id"], dataset["version_id"]
    path = f"v1/datasets/{dataset_id}"
    snapshot = (
        client.get(f"{path}/examples", params={"version_id": version_id})
        .raise_for_status()
        .json()["data"]
    )
    node_ids = {example["id"]: example["node_id"] for example in snapshot["examples"]}
    sha, branch = _git("rev-parse", "HEAD"), _git("rev-parse", "--abbrev-ref", "HEAD")
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    name = f"{experiment.suite}-{sha[:8]}-{timestamp}-{uuid4().hex[:8]}"
    payload = {
        "name": name,
        "version_id": version_id,
        "repetitions": experiment.repeat,
        "metadata": _redact(
            {
                "git_sha": sha,
                "branch": branch,
                "live": experiment.live,
                "repeat": experiment.repeat,
                "task_models": experiment.task_models,
            }
        ),
    }
    if experiment.split is not None:
        payload["splits"] = [experiment.split]
    experiment_id = _post(client, f"{path}/experiments", payload).json()["data"]["id"]
    _upload_runs(client, experiment_id, node_ids, experiment.runs)
    return name


def _upload_runs(
    client: httpx.Client, experiment_id: str, node_ids: dict[str, str], runs: list[Run]
) -> None:
    repetitions: Counter[str] = Counter()
    for result in runs:
        repetitions[result.case_id] += 1
        times = {
            "start_time": result.started_at.isoformat(),
            "end_time": result.ended_at.isoformat(),
        }
        payload = {
            **times,
            "dataset_example_id": node_ids[_example_id(result.case_id)],
            "repetition_number": repetitions[result.case_id],
            "output": _redact(result.output),
        }
        if result.trace_id:
            payload["trace_id"] = result.trace_id
        if result.error:
            payload["error"] = redact_payload_text(result.error)
        run_id = _post(client, f"v1/experiments/{experiment_id}/runs", payload).json()[
            "data"
        ]["id"]
        for evaluation in result.evaluations:
            _post(
                client,
                "v1/experiment_evaluations",
                {
                    **times,
                    "experiment_run_id": run_id,
                    "name": evaluation.name,
                    "annotator_kind": evaluation.annotator_kind,
                    "result": {
                        "score": evaluation.score,
                        "explanation": _redact(evaluation.explanation),
                    },
                    "metadata": _redact(evaluation.metadata),
                },
            )


def publish(
    settings: Settings,
    build_experiment: Callable[[], Experiment],
    *,
    emit: Callable[[str], None],
) -> None:
    """Publish after saving eval results. Report integration failures without payloads."""
    try:
        experiment = build_experiment()
        if not experiment.runs:
            return
        key = settings.phoenix_api_key
        token = key.get_secret_value().strip() if key else ""
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        with httpx.Client(
            base_url=settings.phoenix_base_url.strip(), headers=headers, timeout=3.0
        ) as client:
            name = _upload_experiment(client, experiment)
    except httpx.HTTPStatusError as exc:
        detail = f"HTTP {exc.response.status_code}"
        if exc.response.status_code == 401:
            detail += ", kiểm tra PHOENIX_API_KEY"
        emit(f"Cảnh báo: Bỏ qua đẩy Phoenix ({detail}).")
    except httpx.TimeoutException:
        emit("Cảnh báo: Bỏ qua đẩy Phoenix vì quá thời gian chờ.")
    except (httpx.HTTPError, httpx.InvalidURL, OSError):
        emit("Cảnh báo: Bỏ qua đẩy Phoenix vì không kết nối được.")
    except (KeyError, TypeError, ValueError):
        emit("Cảnh báo: Bỏ qua đẩy Phoenix vì dữ liệu không hợp lệ.")
    else:
        emit(f"Đã đẩy experiment lên Phoenix: {name}")
