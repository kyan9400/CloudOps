from unittest.mock import Mock

import pytest

from scripts import gitops_promote as p

HEAD = "a" * 40
IMAGE = "ghcr.io/kyan9400/cloudops@sha256:"
OLD = f"# Verified main run 1\nimage: {IMAGE}{'1' * 64}\n"
NEW = IMAGE + "2" * 64


@pytest.fixture
def lab(tmp_path, monkeypatch):
    path = tmp_path / "values.yaml"
    path.write_text(OLD)
    run = {
        "head_sha": HEAD,
        "head_branch": "main",
        "event": "push",
        "path": ".github/workflows/ci.yml",
        "status": "completed",
        "conclusion": "success",
        "id": 2,
        "run_attempt": 1,
    }

    def api(route):
        if route == "commits/main":
            return {"sha": HEAD}
        return {"workflow_runs": [run]}

    monkeypatch.setattr(p.agent, "api", api)
    monkeypatch.setattr(p.agent, "verified_image", Mock(return_value=(NEW, "id")))
    return path, run


def test_promote_then_noop(lab, capsys):
    path, _ = lab
    p.promote(path)
    p.agent.verified_image.assert_called_once_with(2, 1, HEAD)
    assert path.read_text() == f"# Verified main run 2\nimage: {NEW}\n"
    p.promote(path)
    assert "Already selected" in capsys.readouterr().out


@pytest.mark.parametrize(
    "change",
    [{"conclusion": "failure"}, {"head_sha": "b" * 40}, {"event": "pull_request"}],
)
def test_ineligible(lab, change):
    path, run = lab
    run.update(change)
    with pytest.raises(ValueError, match="successful"):
        p.promote(path)
    p.agent.verified_image.assert_not_called()
    assert path.read_text() == OLD


def test_moving_main(lab, monkeypatch):
    path, run = lab
    monkeypatch.setattr(
        p.agent,
        "api",
        Mock(side_effect=[{"sha": HEAD}, {"workflow_runs": [run]}, {"sha": "b" * 40}]),
    )
    with pytest.raises(ValueError, match="changed"):
        p.promote(path)
    assert path.read_text() == OLD


def test_refuse_custom_values(lab):
    path, _ = lab
    path.write_text(OLD + "replicaCount: 2\n")
    with pytest.raises(ValueError, match="Unexpected"):
        p.promote(path)
    assert "replicaCount" in path.read_text()
