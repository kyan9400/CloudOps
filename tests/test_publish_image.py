import subprocess
from unittest.mock import Mock, call

import pytest

from scripts import deploy_agent as agent
from scripts import publish_image as pub

HEAD = "a" * 40
IMAGE = "sha256:" + "b" * 64
DIGEST = "sha256:" + "c" * 64
REPO = "ghcr.io/kyan9400/cloudops"
PUSH = f"sha-{HEAD}: digest: {DIGEST} size: 2616\n"
PULL = f"Digest: {DIGEST}\n"


def response(output="", error=""):
    return subprocess.CompletedProcess([], int(bool(error)), output, error)


@pytest.fixture
def runner(monkeypatch):
    docker = Mock()
    sleep = Mock()
    monkeypatch.setattr(pub.subprocess, "run", docker)
    monkeypatch.setattr(pub.time, "sleep", sleep)
    return docker, sleep


def test_unknown_blob_then_success(runner, capsys):
    docker, sleep = runner
    docker.side_effect = [
        response(),
        response(PUSH, "unknown blob"),
        response(error="unknown blob"),
        response(PUSH),
        response(PULL),
        response(IMAGE),
    ]
    assert pub.publish(REPO, HEAD, IMAGE) == (f"{REPO}:sha-{HEAD}", f"{REPO}@{DIGEST}")
    assert sleep.call_args_list == [call(5), call(10)]
    output = capsys.readouterr().out
    prefix = f"{agent.PUBLISH}\t"
    log = f"{prefix}Load and verify tested image\tZ Loaded image ID: {IMAGE}\n"
    log += "".join(
        f"{prefix}Push commit tag and verify digest\tZ {line}\n"
        for line in output.splitlines()
    )
    assert agent.image_from_log(log, HEAD) == (f"{REPO}@{DIGEST}", IMAGE)


def test_pull_timeout_does_not_repeat_push(runner):
    docker, sleep = runner
    docker.side_effect = [
        response(),
        response(PUSH),
        subprocess.TimeoutExpired("docker", 60),
        response(PULL),
        response(IMAGE),
    ]
    pub.publish(REPO, HEAD, IMAGE)
    assert [c.args[0][1] for c in docker.call_args_list] == [
        "tag",
        "push",
        "pull",
        "pull",
        "image",
    ]
    sleep.assert_called_once_with(5)


def test_exhaustion(runner, capsys):
    docker, sleep = runner
    docker.side_effect = [response()] + [
        response(PUSH, "unknown blob private-error")
    ] * 3
    with pytest.raises(pub.PublicationError, match="after 3 attempts"):
        pub.publish(REPO, HEAD, IMAGE)
    assert sleep.call_count == 2
    output = capsys.readouterr().out
    assert "private-error" not in output and DIGEST not in output


@pytest.mark.parametrize(
    "outputs",
    [
        [response(error="denied: unauthorized")],
        [response("missing digest")],
        [response(PUSH + PUSH)],
        [response(PUSH), response(PULL.replace(DIGEST, IMAGE))],
        [response(PUSH), response(PULL), response(DIGEST)],
    ],
)
def test_permanent_failure(runner, outputs, capsys):
    docker, sleep = runner
    docker.side_effect = [response(), *outputs]
    with pytest.raises(pub.PublicationError):
        pub.publish(REPO, HEAD, IMAGE)
    sleep.assert_not_called()
    assert DIGEST not in capsys.readouterr().out
