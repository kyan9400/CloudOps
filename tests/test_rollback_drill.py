import subprocess
from unittest.mock import Mock

import pytest

from scripts import rollback_drill as lab


@pytest.fixture
def database(tmp_path, monkeypatch):
    db = tmp_path / "test.sqlite3"
    monkeypatch.setattr(lab, "slot_info", lambda slot: (slot, f"image-{slot}"))
    monkeypatch.setenv("CLOUDOPS_DEPLOY_TELEGRAM", "0")
    lab.history.initialize(db)
    return db


@pytest.mark.parametrize("active,standby", [("green", "blue"), ("blue", "green")])
@pytest.mark.parametrize("restored", [True, False])
def test_drill(database, monkeypatch, active, standby, restored):
    with lab.history.record(database, 1, 1, "abc", f"image-{standby}"):
        pass
    notify = Mock(return_value=True)
    monkeypatch.setattr(lab.history, "notify", notify)
    monkeypatch.setenv("CLOUDOPS_DEPLOY_TELEGRAM", "1")

    def simulate(cmd, env, **kwargs):
        assert cmd[-1] == "drill"
        assert env["DRILL_ORIGINAL"] == active
        assert env["DRILL_CANDIDATE"] == standby
        if restored:
            lab.history.Path(env["CLOUDOPS_DEPLOY_RESULT"]).write_text("rolled_back")
        return subprocess.CompletedProcess(
            cmd, 1, f"Verified active slot {standby}\nAPI version mismatch\n"
        )

    monkeypatch.setattr(lab.subprocess, "run", simulate)
    if restored:
        lab.drill(database, active)
    else:
        with pytest.raises(subprocess.CalledProcessError):
            lab.drill(database, active)
    row = lab.history.recent(database)[0]
    assert row["source"] == "local rollback drill" and row["run"] < 0
    assert row["outcome"] == ("rolled_back" if restored else "failed")
    notify.assert_called_once()
    message = notify.call_args.args[0]
    assert "[LOCAL ROLLBACK DRILL]" in message and "github.com" not in message


def test_unknown_standby_is_refused(database, monkeypatch):
    deploy = Mock()
    monkeypatch.setattr(lab.subprocess, "run", deploy)
    with pytest.raises(RuntimeError, match="no successful deployment"):
        lab.drill(database, "blue")
    deploy.assert_not_called()
    assert lab.history.recent(database) == []
