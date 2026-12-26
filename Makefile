COMPOSE = docker compose --env-file .env -f infra/docker-compose.yml

.PHONY: up down logs demo lint test eval eval-phoenix fmt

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

eval-phoenix:
	uv run --locked python -m evals.run_evals --suite rag --phoenix
	uv run --locked python -m evals.run_evals --suite tutor --phoenix

fmt:
	uv run --locked ruff format .
