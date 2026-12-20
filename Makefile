.PHONY: test run install

test:
	env -u PYTHONPATH uv run --locked python -m pytest -v

run:
	env -u PYTHONPATH uv run --locked uvicorn app.main:app --reload

install:
	env -u PYTHONPATH uv sync --locked
