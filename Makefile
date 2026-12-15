COMPOSE = docker compose --env-file .env -f infra/docker-compose.yml

.PHONY: up down logs demo lint test eval fmt

up:
	$(COMPOSE) up --build --wait

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f

demo:
	sh infra/dev/demo_setup.sh

lint:
	uv run --locked ruff check .
	uv run --locked ruff format --check .

test:
	uv run --locked pytest

eval:
	uv run --locked python -m evals.run_evals --suite content
	uv run --locked python -m evals.run_evals --suite rag
	uv run --locked python -m evals.run_evals --suite tutor
	uv run --locked python -m evals.run_evals --suite analytics

fmt:
	uv run --locked ruff format .
