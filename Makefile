.PHONY: test

test:
	env -u PYTHONPATH uv run --locked python -m pytest -v
