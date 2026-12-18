import re
from pathlib import Path

import yaml

INFRA = Path(__file__).resolve().parents[2] / "infra"


def test_local_phoenix_is_opt_in_and_loopback_only():
    services = yaml.safe_load(
        (INFRA / "docker-compose.yml").read_text(encoding="utf-8")
    )["services"]
    phoenix = services["phoenix"]
    init = services["phoenix-db-init"]
    assert phoenix["profiles"] == init["profiles"] == ["observability"]
    assert re.fullmatch(
        r"arizephoenix/phoenix:version-\d+\.\d+\.\d+-nonroot", phoenix["image"]
    )
    assert phoenix["ports"] == ["127.0.0.1:6006:6006"]
    assert phoenix["environment"]["PHOENIX_POSTGRES_DB"] == "phoenix"
    assert (
        phoenix["depends_on"]["phoenix-db-init"]["condition"]
        == "service_completed_successfully"
    )
    assert init["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert "phoenix" not in services["agent"]["depends_on"]
    assert services["agent"]["environment"][
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"
    ].endswith(":-}")


def test_production_phoenix_auth_and_internal_otlp():
    prod = INFRA / "prod"
    services = yaml.safe_load(
        (prod / "docker-compose.prod.yml").read_text(encoding="utf-8")
    )["services"]
    phoenix = services["phoenix"]
    assert re.fullmatch(
        r"arizephoenix/phoenix:version-\d+\.\d+\.\d+-nonroot", phoenix["image"]
    )
    assert "ports" not in phoenix
    assert "ports" not in services["phoenix-db-init"]
    assert phoenix["environment"]["PHOENIX_ENABLE_AUTH"] == "true"
    assert phoenix["environment"]["PHOENIX_POSTGRES_DB"] == "phoenix"
    assert phoenix["environment"]["PHOENIX_POSTGRES_USER"] == "lms_phoenix"
    assert phoenix["environment"]["PHOENIX_SECRET"] == "${PHOENIX_SECRET:-}"
    assert "phoenix" not in services["agent"]["depends_on"]
    assert "depends_on" not in services["caddy"]
    caddy = (prod / "Caddyfile").read_text(encoding="utf-8")
    assert "handle /phoenix/v1/traces* {\n\t\trespond 404" in caddy
    assert "handle_path /phoenix/* {\n\t\treverse_proxy phoenix:6006" in caddy
    bootstrap = (prod / "bootstrap.sh").read_text(encoding="utf-8")
    assert re.search(
        r"if ! timeout .* up -d --wait --wait-timeout \d+ phoenix; then", bootstrap
    )
