import subprocess
from unittest.mock import Mock

import pytest

from scripts import deploy_agent as agent

HEAD = "1" * 40
IMAGE = "sha256:" + "2" * 64
DIGEST = "sha256:" + "3" * 64
LOAD = f"{agent.PUBLISH}\tLoad and verify tested image\t2026-01-01T00:00:00Z "
PUSH = f"{agent.PUBLISH}\tPush commit tag and verify digest\t2026-01-01T00:00:00Z "
LOG = f"{LOAD}Loaded image ID: {IMAGE}\n{PUSH}sha-{HEAD}: digest: {DIGEST} size: 12\n{PUSH}Digest: {DIGEST}\n"
RUN = {
    "id": 42,
    "run_attempt": 1,
    "head_sha": HEAD,
    "head_branch": "main",
    "event": "push",
    "path": ".github/workflows/ci.yml",
    "status": "completed",
    "conclusion": "success",
}


@pytest.mark.parametrize(
    "change",
    [
        {"event": "pull_request"},
        {"head_sha": "0" * 40},
        {"head_branch": "feature"},
        {"conclusion": "failure"},
        {"status": "in_progress"},
        {"path": "other.yml"},
    ],
)
def test_reject_untrusted_run(change):
    assert not agent.eligible(RUN | change, HEAD)


@pytest.mark.parametrize(
    "log",
    [
        "",
        LOG + LOG,
        LOG.replace(HEAD, "0" * 40),
        LOG.replace(f"Digest: {DIGEST}", f"Digest: {IMAGE}"),
        LOG.replace(IMAGE, "not-an-image"),
    ],
)
def test_reject_unverified_image(log):
    with pytest.raises(ValueError):
        agent.image_from_log(log, HEAD)


@pytest.fixture
def lab(monkeypatch, tmp_path):
    monkeypatch.delenv("CLOUDOPS_DEPLOY_TELEGRAM", raising=False)
    job = {"id": 7, "name": agent.PUBLISH, "conclusion": "success"}
    responses = {
        "commits/main": {"sha": HEAD},
        "actions/workflows/ci.yml/runs?branch=main&event=push&per_page=1": {
            "workflow_runs": [RUN]
        },
        "actions/runs/42/attempts/1/jobs": {"jobs": [job]},
    }
    monkeypatch.setattr(agent, "lab_ready", lambda: True)
    monkeypatch.setattr(agent.history, "DB", tmp_path / "deployments.sqlite3")
    monkeypatch.setattr(agent, "STATE", tmp_path / "attempt")
    monkeypatch.setattr(agent, "api", responses.__getitem__)
    monkeypatch.setattr(agent, "gh", Mock(return_value=LOG))
    deploy = Mock()
    monkeypatch.setattr(agent.subprocess, "run", deploy)
    return job, deploy


def test_skipped_publish(lab):
    job, deploy = lab
    job["conclusion"] = "skipped"
    with pytest.raises(ValueError):
        agent.poll(True, "0.1.0")
    deploy.assert_not_called()


def test_check_then_deploy_only_once(lab):
    _, deploy = lab
    agent.poll(False, "0.1.0")
    deploy.assert_not_called()
    assert not agent.STATE.exists()
    agent.poll(True, "0.1.0")
    agent.poll(True, "0.1.0")
    deploy.assert_called_once()
    env = deploy.call_args.kwargs["env"]
    assert env["IMAGE_REF"] == f"ghcr.io/kyan9400/cloudops@{DIGEST}"
    assert env["IMAGE_ID"] == IMAGE


def test_failed_deploy_does_not_loop(lab):
    _, deploy = lab
    deploy.side_effect = subprocess.CalledProcessError(1, "deploy")
    with pytest.raises(subprocess.CalledProcessError):
        agent.poll(True, "0.1.0")
    agent.poll(True, "0.1.0")
    deploy.assert_called_once()


def test_wrong_engine_preserves_attempt(lab, monkeypatch):
    _, deploy = lab
    agent.STATE.write_text("previous")
    monkeypatch.setattr(agent, "lab_ready", lambda: False)
    with pytest.raises(ValueError, match="Holding traffic"):
        agent.poll(True, "0.1.0")
    assert agent.STATE.read_text() == "previous"
    deploy.assert_not_called()


def test_publication_alert(lab, monkeypatch):
    job, deploy = lab
    job.update(
        conclusion="failure",
        steps=[{"name": "Push commit tag and verify digest", "conclusion": "failure"}],
    )
    monkeypatch.setitem(RUN, "conclusion", "failure")
    monkeypatch.setenv("CLOUDOPS_DEPLOY_TELEGRAM", "1")
    send = Mock(side_effect=[False, True])
    monkeypatch.setattr(agent.history, "notify", send)
    agent.poll(False, "0.1.0")
    send.assert_not_called()
    agent.poll(True, "0.1.0")
    agent.poll(True, "0.1.0")
    agent.poll(True, "0.1.0")
    assert send.call_count == 2
    assert "GHCR publication failed" in send.call_args.args[0]
    assert "/runs/42/attempts/1" in send.call_args.args[0]
    assert not agent.STATE.exists()
    deploy.assert_not_called()


@pytest.mark.parametrize(
    "change", [{"event": "pull_request"}, {"head_sha": "0" * 40}, {}]
)
def test_unrelated_failure_is_silent(lab, monkeypatch, change):
    job, deploy = lab
    job.update(
        conclusion="failure",
        steps=[{"name": "Download tested image", "conclusion": "failure"}],
    )
    monkeypatch.setitem(RUN, "conclusion", "failure")
    for k, v in change.items():
        monkeypatch.setitem(RUN, k, v)
    monkeypatch.setenv("CLOUDOPS_DEPLOY_TELEGRAM", "1")
    send = Mock()
    monkeypatch.setattr(agent.history, "notify", send)
    agent.poll(True, "0.1.0")
    send.assert_not_called()
    deploy.assert_not_called()


def test_agent_performance_rollback_is_recorded_once(lab):
    import sqlite3
    from pathlib import Path

    _, deploy = lab

    def reject(cmd, *, env, **kwargs):
        assert cmd == ["bash", "scripts/blue-green.sh", "deploy"]
        assert (
            Path(env["CLOUDOPS_PERF_DIR"])
            == agent.history.DB.parent / "releases" / "42-1"
        )
        Path(env["CLOUDOPS_DEPLOY_RESULT"]).write_text("rolled_back")
        raise subprocess.CalledProcessError(1, cmd)

    deploy.side_effect = reject
    with pytest.raises(subprocess.CalledProcessError):
        agent.poll(True, "0.1.0")
    agent.poll(True, "0.1.0")
    deploy.assert_called_once()
    with sqlite3.connect(agent.history.DB) as db:
        assert db.execute("select outcome from deployments").fetchall() == [
            ("rolled_back",)
        ]
