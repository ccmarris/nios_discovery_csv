.PHONY: install dev-install lint format test test-cov check clean

install:
	pip install .

dev-install:
	pip install -e ".[dev]"

lint:
	ruff check .

format:
	ruff format .

test:
	pytest tests/

test-cov:
	pytest tests/ --cov=. --cov-report=term-missing

# Run everything CI would
check: lint test

clean:
	rm -rf .pytest_cache .ruff_cache __pycache__ */__pycache__ .coverage htmlcov build dist *.egg-info
