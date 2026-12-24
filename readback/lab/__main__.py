"""Create a private display only after the outer environment passes inspection."""

import base64
import json
import os
import signal
import socket
import subprocess
import sys
from pathlib import Path


def require_guest() -> None:
    if (
        "wsl2" not in os.uname().release.lower()
        or not Path("/.dockerenv").is_file()
        or os.getuid() != 10001
        or not os.statvfs("/").f_flag & os.ST_RDONLY
        or {name for _, name in socket.if_nameindex()} != {"lo"}
    ):
        raise SystemExit("Require offline, read-only Docker Desktop WSL2 guest, uid 10001")
    for path in ("/mnt/c", "/run/desktop", "/mnt/wslg", "/dev/input", "/var/run/docker.sock"):
        if Path(path).exists():
            raise SystemExit("Foreign resource")
    for var in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS"):
        if os.getenv(var):
            raise SystemExit("Unexpected display or bus")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    if int(status["CapEff"], 16) or int(status["NoNewPrivs"]) != 1:
        raise SystemExit("Drop capabilities and enable no-new-privileges")
    mounts = [line.split()[4] for line in Path("/proc/self/mountinfo").read_text().splitlines()]
    allowed = {
        "/",
        "/tmp",
        "/usr/sbin/docker-init",
        "/etc/hosts",
        "/etc/hostname",
        "/etc/resolv.conf",
    }
    if any(m not in allowed and m.split("/")[1] not in ("proc", "sys", "dev") for m in mounts):
        raise SystemExit(f"Unexpected mount points: {mounts}")


def main() -> None:
    require_guest()
    batch_input = None
    if sys.argv[1:2] == ["batch"]:
        from .batch import screen_input

        signal.alarm(600)
        batch_input = sys.stdin.buffer.read(65537)
        signal.alarm(0)
        try:
            decision = screen_input(batch_input, sys.argv[2:])
        except (ValueError, RecursionError) as error:
            raise SystemExit(f"Invalid input: {error}") from None
        if decision is not None:
            print(json.dumps(decision))
            raise SystemExit(0 if decision.get("ready") else 2)
    Path("/tmp/.X11-unix").mkdir(mode=0o700, exist_ok=True)
    args = ["python", "-m", "lab.run", *sys.argv[1:]]
    if sys.argv[1:] == ["profile"]:
        args = ["python", "-m", "lab.profile"]
    if sys.argv[1:] == ["readiness"]:
        args = ["python", "-m", "lab.readiness"]
    if sys.argv[1:] == ["races"]:
        args = ["python", "-m", "lab.races"]
    if sys.argv[1:] == ["test"]:
        args = ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q", "tests"]
    os.environ["GTK_A11Y"] = "always"
    command = [
        "timeout",
        "-k",
        "5",
        "600",
        "dbus-run-session",
        "--",
        "xvfb-run",
        "-s",
        "-screen 0 760x460x24 -nolisten tcp",
        *args,
    ]
    structured = {
        "batch",
        "bench",
        "rotate",
        "controls",
        "races",
        "profile",
        "scope",
        "editor",
        "readiness",
        "ordering",
    }
    if len(sys.argv) > 1 and sys.argv[1] in structured and "--frames" not in sys.argv[2:]:
        result = subprocess.run(command, input=batch_input, stdout=subprocess.PIPE, check=False)
        for line in result.stdout.splitlines():
            if line.startswith(b"BATCH "):
                print(line[6:].decode())
            if line.startswith(b"OUTPUT results.json "):
                sys.stdout.buffer.write(base64.b64decode(line.split()[2], validate=True))
        raise SystemExit(result.returncode)
    os.execvp("timeout", command)


if __name__ == "__main__":
    main()
