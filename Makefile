.PHONY: test run install lint format format-check check

test:
	env -u PYTHONPATH uv run --locked python -m pytest -v

run:
	env -u PYTHONPATH uv run --locked uvicorn app.main:app --reload

install:
	env -u PYTHONPATH uv sync --locked

lint:
	uv run --locked ruff check .

format:
	uv run --locked ruff format .

format-check:
	uv run --locked ruff format --check .

check: lint format-check test

.PHONY: demo
demo:
	env -u PYTHONPATH uv run --locked python -m scripts.demo

.PHONY: deploy-preview
deploy-preview:
	bash scripts/deploy-preview.sh

.PHONY: deploy-local
deploy-local:
	bash scripts/deploy-local.sh

.PHONY: test-rollback
test-rollback:
	bash scripts/test-rollback.sh

.PHONY: bg-start bg-blue bg-green bg-stop
bg-start bg-blue bg-green bg-stop:
	bash scripts/blue-green.sh $(@:bg-%=%)

.PHONY: bg-versions
bg-versions:
	bash scripts/bg-versions.sh prepare

.PHONY: bg-test-rollback
bg-test-rollback:
	bash scripts/bg-versions.sh test

.PHONY: bg-deploy
bg-deploy:
	bash scripts/blue-green.sh deploy

.PHONY: agent-check agent-once agent-watch
agent-check:
	python3 scripts/deploy_agent.py
agent-once:
	python3 scripts/deploy_agent.py --apply
agent-watch:
	python3 -u scripts/deploy_agent.py --apply --watch

.PHONY: deployment-history
deployment-history:
	python3 scripts/deployment_history.py

.PHONY: rollback-drill
rollback-drill:
	python3 -m scripts.rollback_drill

.PHONY: tf-plan tf-drift-check tf-drift-drill
tf-plan:
	terraform -chdir=infra/terraform plan -input=false -lock-timeout=10s

tf-drift-check:
	python3 -m scripts.tf_drift check

tf-drift-drill:
	python3 -m scripts.tf_drift drill

.PHONY: k8s-failure-drill
k8s-failure-drill:
	env -u PYTHONPATH python3 -u -m scripts.k8s_failure_drill

.PHONY: helm-rollback-drill
helm-rollback-drill:
	env -u PYTHONPATH python3 -u -m scripts.helm_rollback_drill

.PHONY: gitops-drift-drill
gitops-drift-drill:
	env -u PYTHONPATH python3 -u -m scripts.gitops_drift_drill

.PHONY: gitops-promote
gitops-promote:
	env -u PYTHONPATH python3 -u -m scripts.gitops_promote

.PHONY: soak-test
soak-test:
	env -u PYTHONPATH python3 -u -m scripts.soak

.PHONY: perf-baseline perf-check
perf-baseline perf-check:
	env -u PYTHONPATH python3 -u -m scripts.performance $(@:perf-%=%)

.PHONY: perf-rollback-drill
perf-rollback-drill:
	env -u PYTHONPATH python3 -u -m scripts.performance_drill

.PHONY: canary-drill
canary-drill:
	env -u PYTHONPATH python3 -u -m scripts.performance_drill --scenario promote

.PHONY: canary-fix-drill
canary-fix-drill:
	env -u PYTHONPATH python3 -u -m scripts.performance_drill --scenario fix

.PHONY: canary-retry-drill
canary-retry-drill:
	env -u PYTHONPATH python3 -u -m scripts.performance_drill --scenario retry
