import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_rag_uses_pinned_torch_from_explicit_cpu_index():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    uv = project["tool"]["uv"]
    index = next(index for index in uv["index"] if index["name"] == "pytorch-cpu")

    assert index["url"] == "https://download.pytorch.org/whl/cpu"
    assert index["explicit"] is True
    assert uv["sources"]["torch"] == {"index": index["name"]}
    assert "torch==2.15.0" in project["dependency-groups"]["rag"]


def test_agent_caches_optional_dependency_group_before_copying_source():
    dockerfile = (ROOT / "infra/agent.Dockerfile").read_text(encoding="utf-8")
    sync_dependencies, sync_project = [
        line for line in dockerfile.splitlines() if line.startswith("RUN uv sync ")
    ]
    optional_group = '${UV_GROUP:+--group "$UV_GROUP"}'

    assert "--no-install-project" in sync_dependencies.split()
    assert "--no-editable" in sync_project.split()
    assert sync_dependencies.endswith(optional_group)
    assert sync_project.endswith(optional_group)
    assert (
        dockerfile.index("ARG UV_GROUP=\n")
        < dockerfile.index(sync_dependencies)
        < dockerfile.index("COPY src/ src/")
        < dockerfile.index(sync_project)
    )
