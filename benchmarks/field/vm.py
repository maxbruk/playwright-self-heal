"""Launch the test targets in Docker Desktop's Linux VM. Stdio is the only channel."""

import json
import subprocess
from contextlib import contextmanager

IMAGE = "browser-field:local"
DOCKER = ["docker", "--context", "desktop-linux"]


@contextmanager
def guest(mode):
    if mode not in {"replay", "desktop"}:
        raise ValueError(mode)
    kernel = (
        subprocess.check_output(
            [*DOCKER, "info", "--format", "{{.OSType}} {{.KernelVersion}}"], text=True
        )
        .strip()
        .lower()
    )
    if not kernel.startswith("linux ") or "wsl2" not in kernel:
        raise RuntimeError("This harness requires the Docker Desktop Linux VM")
    cmd = [
        *DOCKER,
        "run",
        "-i",
        "--rm",
        "--init",
        "--network",
        "none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit",
        "160",
        "--memory",
        "2g",
        "--cpus",
        "2",
        "--shm-size",
        "256m",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777",
        "--user",
        "10001:10001",
        IMAGE,
        mode,
    ]
    with subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8"
    ) as proc:

        def receive():
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("Guest closed without a response")
            return json.loads(line)

        def request(payload):
            proc.stdin.write(json.dumps(payload) + "\n")
            proc.stdin.flush()
            return receive()

        try:
            proof = receive()
            if (
                "wsl2" not in proof["kernel"]
                or proof["network"] != "none"
                or proof["user"] != 10001
            ):
                raise RuntimeError("Unexpected guest identity")
            yield request
        finally:
            proc.stdin.close()
            if proc.wait(timeout=20):
                raise RuntimeError("Guest failed")
