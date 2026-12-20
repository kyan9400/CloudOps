.PHONY: test run

test:
	env -u PYTHONPATH uv run --locked python -m pytest -v

run:
	env -u PYTHONPATH uv run --locked uvicorn app.main:app --reload
