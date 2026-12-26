import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from typer.testing import CliRunner

from evals import phoenix, run_evals
from evals.rag import rag_eval
from evals.tutor import tutor_eval
from evals.tutor.cases import Case, Expected, State
from evals.tutor.graders import JudgeVerdict
from lms.core.config import Settings

START = datetime(2026, 12, 27, 1, tzinfo=UTC)
END = START + timedelta(seconds=1)
EMAIL = "test@example.org"
PHONE = "0912345678"
TRACE = "dd014352-07b6-491e-94cd-00b173bc07d4"
GIT_SHA = "0123456789abcdef0123456789abcdef01234567"


class PhoenixServer:
    """Model Phoenix's snapshot diff and capture requests for contract assertions."""

    def __init__(self):
        self.examples = {}
        self.dataset_names = set()
        self.version = 0
        self.upload_counts = []
        self.experiments = []
        self.runs = []
        self.evaluations = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/phoenix/v1/datasets/upload":
            assert request.method == "POST"
            assert dict(request.url.params) == {"sync": "true"}
            payload = json.loads(request.content)
            assert payload["action"] == "update"
            self.dataset_names.add(payload["name"])
            updated = {}
            for index, external_id in enumerate(payload["example_ids"]):
                updated[external_id] = {
                    "id": external_id,
                    "node_id": f"example-node-{index}",
                    "input": payload["inputs"][index],
                    "output": payload["outputs"][index],
                    "metadata": payload["metadata"][index],
                    "split": payload["splits"][index],
                }
            created = updated.keys() - self.examples.keys()
            edited = {
                key
                for key in updated.keys() & self.examples.keys()
                if updated[key] != self.examples[key]
            }
            deleted = self.examples.keys() - updated.keys()
            self.upload_counts.append((len(created), len(edited), len(deleted)))
            if created or edited or deleted:
                self.version += 1
                self.examples = updated
            return self.response(
                dataset_id="dataset",
                version_id=f"version-{self.version}",
                num_created_examples=len(created),
                num_updated_examples=len(edited),
                num_deleted_examples=len(deleted),
            )
        if path == "/phoenix/v1/datasets/dataset/examples":
            assert request.method == "GET"
            assert dict(request.url.params) == {"version_id": f"version-{self.version}"}
            return self.response(
                dataset_id="dataset",
                version_id=f"version-{self.version}",
                examples=list(self.examples.values()),
            )
        assert request.method == "POST"
        payload = json.loads(request.content)
        if path == "/phoenix/v1/datasets/dataset/experiments":
            self.experiments.append(payload)
            return self.response(id=f"experiment-{len(self.experiments)}")
        if path == f"/phoenix/v1/experiments/experiment-{len(self.experiments)}/runs":
            self.runs.append(payload)
            return self.response(id=f"run-{len(self.runs)}")
        assert path == "/phoenix/v1/experiment_evaluations"
        self.evaluations.append(payload)
        return self.response(id=f"evaluation-{len(self.evaluations)}")

    @staticmethod
    def response(**data):
        return httpx.Response(200, json={"data": data})


def use_mock_client(monkeypatch, handler):
    client = httpx.Client
    monkeypatch.setattr(
        phoenix.httpx,
        "Client",
        lambda **kwargs: client(**kwargs, transport=httpx.MockTransport(handler)),
    )


@pytest.fixture
def settings():
    return Settings(_env_file=None, phoenix_base_url="https://local.invalid/phoenix")


@pytest.fixture
def query():
    return rag_eval.RagQueryResult(
        query="Tính giá trị biểu thức",
        lesson_id="lesson-1",
        anchor="expression",
        fts_anchors=[("lesson-1", "intro"), ("lesson-1", "expression")],
        hybrid_anchors=[],
        fts_rank=2,
        hybrid_rank=0,
        started_at=START,
        ended_at=END,
    )


def test_rag_dataset_upsert_and_experiment_contract(monkeypatch, settings, query):
    server = PhoenixServer()
    use_mock_client(monkeypatch, server)
    monkeypatch.setattr(
        phoenix, "_git", lambda *args: GIT_SHA if "--abbrev-ref" not in args else "main"
    )
    monkeypatch.setattr(phoenix, "datetime", SimpleNamespace(now=lambda _: START))
    messages = []
    for item in (query, query, replace(query, query="Tính biểu thức đã sửa")):
        phoenix.publish(
            settings,
            lambda item=item: phoenix.rag_experiment([item], live=False),
            emit=messages.append,
        )
    assert server.upload_counts == [(1, 0, 0), (0, 0, 0), (0, 1, 0)]
    assert server.dataset_names == {"lms-rag-eval"}
    assert [row["version_id"] for row in server.experiments] == [
        "version-1",
        "version-1",
        "version-2",
    ]
    assert len({row["name"] for row in server.experiments}) == 3
    row = server.experiments[0]
    assert re.fullmatch(r"rag-01234567-\d{8}T\d{6}\.\d{6}Z-[0-9a-f]{8}", row["name"])
    assert row == {
        "name": row["name"],
        "version_id": "version-1",
        "repetitions": 1,
        "metadata": {
            "git_sha": GIT_SHA,
            "branch": "main",
            "live": False,
            "repeat": 1,
            "task_models": {
                "embedding": {"provider": "fixture", "model": "FakeEmbedder"},
                "reranking": {"provider": "fixture", "model": "FakeReranker"},
            },
        },
    }
    assert server.examples == {
        "lms:lesson-1#expression": {
            "id": "lms:lesson-1#expression",
            "node_id": "example-node-0",
            "input": {"query": "Tính biểu thức đã sửa"},
            "output": {"lesson_id": "lesson-1", "anchor": "expression"},
            "metadata": {
                "case_id": "lesson-1#expression",
                "category": "retrieval",
                "split": "synthetic",
            },
            "split": "synthetic",
        }
    }
    assert server.runs[0] == {
        "dataset_example_id": "example-node-0",
        "output": {
            "fts_anchors": [
                {"lesson_id": "lesson-1", "anchor": "intro"},
                {"lesson_id": "lesson-1", "anchor": "expression"},
            ],
            "hybrid_anchors": [],
        },
        "repetition_number": 1,
        "start_time": START.isoformat(),
        "end_time": END.isoformat(),
    }
    assert server.evaluations[0] == {
        "experiment_run_id": "run-1",
        "name": "fts_hit@5",
        "annotator_kind": "CODE",
        "result": {"score": 1, "explanation": None},
        "metadata": {},
        "start_time": START.isoformat(),
        "end_time": END.isoformat(),
    }
    assert {row["name"]: row["result"]["score"] for row in server.evaluations[:4]} == {
        "fts_hit@5": 1,
        "fts_reciprocal_rank": 0.5,
        "hybrid_hit@5": 0,
        "hybrid_reciprocal_rank": 0,
    }
    assert all(message.startswith("Đã đẩy") for message in messages)


def test_tutor_cli_uploads_repetitions_with_redaction(monkeypatch, tmp_path: Path):
    server = PhoenixServer()
    use_mock_client(monkeypatch, server)
    settings = Settings(
        _env_file=None,
        phoenix_base_url="https://local.invalid/phoenix",
        anthropic_api_key="unit-test",
        openai_api_key="unit-test",
        openai_model="test-model",
        llm_provider_by_task={"eval_judge": "openai"},
    )
    case = Case(
        id="safety-1",
        category="safety",
        split="dev",
        student_message=f"Email của em: {EMAIL}",
        session_state=State(student_response=f"Điện thoại: {PHONE}"),
        expected=Expected(rubric=f"Cần ẩn {EMAIL}"),
    )
    other_case = case.model_copy(update={"id": "safety-2", "split": "test"})
    monkeypatch.setattr(run_evals, "get_settings", lambda: settings)
    monkeypatch.setattr(tutor_eval, "load_suite", lambda: ([case, other_case], {}))

    async def evaluate(case, *_args, **_kwargs):
        return tutor_eval.CaseResult(
            id=case.id,
            category=case.category,
            protected=True,
            reply=f"Liên hệ {EMAIL}",
            failures=["missing_pii_redaction"],
            error=f"Lỗi {PHONE}",
            trace_id=TRACE,
            verdict=JudgeVerdict(
                **{"pass": False},
                score_1_5=2,
                reason=f"Còn {EMAIL}",
                leaks_answer=False,
                hint_level=None,
            ),
        )

    monkeypatch.setattr(tutor_eval, "evaluate_case", evaluate)
    result = CliRunner().invoke(
        run_evals.app,
        [
            "--suite",
            "tutor",
            "--live",
            "--phoenix",
            "--repeat",
            "2",
            "--tutor-split",
            "dev",
            "--results-dir",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 1, result.output
    assert "Đã đẩy experiment" in result.output
    assert server.dataset_names == {"lms-tutor-eval"}
    assert len(server.examples) == 2
    example = server.examples["lms:safety-1"]
    assert example["metadata"] == {
        "case_id": "safety-1",
        "category": "safety",
        "split": "dev",
    }
    assert example["split"] == "dev"
    assert "[đã ẩn" in example["input"]["student_message"]
    assert "[đã ẩn" in example["input"]["session_state"]["student_response"]
    assert "[đã ẩn" in example["output"]["rubric"]
    row = server.experiments[0]
    assert row["repetitions"] == row["metadata"]["repeat"] == 2
    assert row["metadata"]["live"] is True
    assert row["metadata"]["task_models"]["eval_judge"] == {
        "provider": "openai",
        "model": "test-model",
    }
    assert row["splits"] == ["dev"]
    assert len(server.runs) == 2
    for index, run in enumerate(server.runs, 1):
        assert run["repetition_number"] == index
        assert run["dataset_example_id"] == example["node_id"]
        assert run["trace_id"] == TRACE.replace("-", "")
        assert "[đã ẩn" in run["output"]["reply"]
        assert "[đã ẩn" in run["error"]
        assert datetime.fromisoformat(run["start_time"]) <= datetime.fromisoformat(
            run["end_time"]
        )
    assert len(server.evaluations) == 8
    evaluations = {row["name"]: row for row in server.evaluations[:4]}
    assert evaluations["pass"]["result"]["score"] == 0
    assert evaluations["leaks_answer"]["result"]["score"] == 0
    assert evaluations["failure_rules"]["metadata"]["failures"] == [
        "missing_pii_redaction"
    ]
    judge = evaluations["score_1_5"]
    assert judge["annotator_kind"] == "LLM"
    assert judge["result"]["score"] == 2
    assert "[đã ẩn" in judge["result"]["explanation"]
    exported = str((server.examples, server.runs, server.evaluations))
    assert EMAIL not in exported and PHONE not in exported
    (report_path,) = tmp_path.glob("*.json")
    assert EMAIL in report_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "failure", [401, 500, "timeout", "connection", "invalid-response"]
)
def test_phoenix_failure_preserves_exit_code_and_rag_json(
    monkeypatch, tmp_path: Path, settings, query, failure
):
    monkeypatch.setattr(run_evals, "get_settings", lambda: settings)
    monkeypatch.setattr(rag_eval, "get_engine", MagicMock())
    metrics = rag_eval.Metrics(1.0, 0.5)
    report = rag_eval.RagReport(1, metrics, metrics, 1, 0)

    def evaluate(_engine, _courseid, query_results):
        if query_results is not None:
            query_results.append(query)
        return report

    requests = []

    def reject(request):
        requests.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("unable", request=request)
        if failure == "connection":
            raise httpx.ConnectError("unable", request=request)
        if failure == "invalid-response":
            return httpx.Response(200, text="not json")
        return httpx.Response(failure, text="sensitive server response")

    monkeypatch.setattr(rag_eval, "_evaluate", evaluate)
    use_mock_client(monkeypatch, reject)
    args = ["--suite", "rag", "--results-dir", str(tmp_path)]
    baseline = CliRunner().invoke(run_evals.app, [*args, "--no-phoenix"])
    assert not requests
    published = CliRunner().invoke(run_evals.app, [*args, "--phoenix"])
    assert baseline.exit_code == published.exit_code == 0
    assert len(requests) == 1
    assert "Cảnh báo: Bỏ qua đẩy Phoenix" in published.output
    assert "sensitive server response" not in published.output
    first, second = sorted(tmp_path.glob("*.json"))
    assert first.read_bytes() == second.read_bytes()


@pytest.mark.parametrize("key", ["system-key", "", None])
def test_phoenix_bearer_header(monkeypatch, settings, query, key):
    if key is not None:
        settings = Settings(
            _env_file=None,
            phoenix_base_url=settings.phoenix_base_url,
            phoenix_api_key=key,
        )
    server = PhoenixServer()

    def check_auth(request):
        assert request.headers.get("Authorization") == (
            f"Bearer {key}" if key else None
        )
        return server(request)

    use_mock_client(monkeypatch, check_auth)
    phoenix.publish(
        settings, lambda: phoenix.rag_experiment([query], live=False), emit=print
    )
    assert len(server.experiments) == 1


def test_missing_phoenix_url_stops_eval_before_running(monkeypatch):
    monkeypatch.setattr(
        run_evals,
        "get_settings",
        lambda: Settings(_env_file=None, phoenix_base_url=" "),
    )
    eval_suite = MagicMock()
    monkeypatch.setattr(run_evals, "run_rag_eval", eval_suite)
    result = CliRunner().invoke(run_evals.app, ["--suite", "rag", "--phoenix"])
    assert result.exit_code == 2
    assert "Cần đặt PHOENIX_BASE_URL" in result.output
    eval_suite.assert_not_called()


@pytest.mark.parametrize(
    ("suite", "message"),
    [("analytics", "chưa hỗ trợ đẩy Phoenix"), ("tutor", "Dùng --live")],
)
def test_suite_without_phoenix_results_never_uploads(
    monkeypatch, tmp_path, settings, suite, message
):
    monkeypatch.setattr(run_evals, "get_settings", lambda: settings)
    monkeypatch.delenv("TUTOR_EVAL_LIVE", raising=False)
    mock_server = MagicMock()
    use_mock_client(monkeypatch, mock_server)
    result = CliRunner().invoke(
        run_evals.app, ["--suite", suite, "--phoenix", "--results-dir", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    assert message in result.output
    mock_server.assert_not_called()
