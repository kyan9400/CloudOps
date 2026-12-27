"""Publish the tested image and emit one verified digest pair for the agent."""

import os
import re
import subprocess
import sys
import time

DIGEST = r"sha256:[0-9a-f]{64}"
DELAYS = (5, 10)
TRANSIENT = re.compile(
    r"unknown blob|blob unknown|timeout|timed out|connection (reset|refused)|"
    r"temporary failure|temporarily unavailable|unexpected eof|too many requests|"
    r"bad gateway|service unavailable|internal server error|\b(429|500|502|503|504)\b",
    re.IGNORECASE,
)


class PublicationError(Exception):
    pass


class TransientError(PublicationError):
    pass


def docker(*args):
    try:
        result = subprocess.run(
            ["docker", *args], capture_output=True, text=True, timeout=60, check=False
        )
    except subprocess.TimeoutExpired:
        raise TransientError(f"{args[0]} timed out") from None
    if result.returncode:
        # Never forward registry errors or partial digest lines to the agent.
        if TRANSIENT.search(result.stderr + "\n" + result.stdout):
            raise TransientError(f"temporary {args[0]} failure")
        raise PublicationError(f"docker {args[0]} failed (exit {result.returncode})")
    return result.stdout


def unique(pattern, output):
    matches = re.findall(pattern, output, re.MULTILINE)
    if len(matches) != 1:
        raise PublicationError("Missing or ambiguous registry digest")
    return matches[0]


def publish(repository, revision, image):
    if not re.fullmatch(DIGEST, image) or not re.fullmatch("[0-9a-f]{40}", revision):
        raise PublicationError("Invalid image ID or commit")
    tag = f"{repository}:sha-{revision}"
    docker("tag", image, tag)
    digest = None
    for attempt in range(len(DELAYS) + 1):
        try:
            if digest is None:
                digest, size = unique(
                    rf"^sha-{revision}: digest: ({DIGEST}) size: ([0-9]+)$",
                    docker("push", tag),
                )
            ref = f"{repository}@{digest}"
            pulled = unique(rf"^Digest: ({DIGEST})$", docker("pull", ref))
            if pulled != digest:
                raise PublicationError("Push and pull digests differ")
            if docker("image", "inspect", "--format", "{{.Id}}", ref).strip() != image:
                raise PublicationError("Pulled image differs from the tested image")
        except TransientError as error:
            if attempt == len(DELAYS):
                raise PublicationError(
                    f"{error} after {attempt + 1} attempts"
                ) from None
            delay = DELAYS[attempt]
            print(f"Attempt {attempt + 1}: {error}. Retrying in {delay}s", flush=True)
            time.sleep(delay)
        else:
            print(f"sha-{revision}: digest: {digest} size: {size}")
            print(f"Digest: {pulled}")
            return tag, ref


if __name__ == "__main__":
    try:
        tag, ref = publish(
            "ghcr.io/" + os.environ["GITHUB_REPOSITORY"].lower(),
            os.environ["GITHUB_SHA"],
            os.environ["IMAGE_ID"],
        )
    except PublicationError as error:
        sys.exit(str(error))
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print(f"Verified image {tag}\n\nDeploy by digest {ref}", file=summary)
