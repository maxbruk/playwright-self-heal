"""The only component that dispatches actions. Runs inside the disposable Linux guest."""

import json
import os
import socket
import subprocess
import sys
from pathlib import Path


def isolation():
    kernel = os.uname().release.lower()
    if "wsl2" not in kernel or not Path("/.dockerenv").exists() or os.getuid() == 0:
        raise RuntimeError("Expected an unprivileged guest in the Docker Desktop WSL2 VM")
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("Networking must be off")
    forbidden = ["/mnt/c", "/run/desktop", "/var/run/docker.sock", "/mnt/wslg", "/dev/input"]
    if (
        any(Path(name).exists() for name in forbidden)
        or os.getenv("DISPLAY")
        or os.getenv("WAYLAND_DISPLAY")
    ):
        raise RuntimeError("Unexpected host resources")
    if not os.statvfs("/").f_flag & os.ST_RDONLY:
        raise RuntimeError("Expected a read-only filesystem")
    return {"kernel": kernel, "network": "none", "user": os.getuid()}


def send(obj):
    print(json.dumps(obj), flush=True)


def replay(request):
    from playwright.sync_api import sync_playwright

    from .scenarios import suite
    from .targets import click, screen

    cases = {case.key: case for case in suite()}
    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(executable_path="/usr/bin/chromium")
        answers = {}
        for key, selectors in request.items():
            answers[key] = {}
            for selector in selectors:
                with screen(chrome, cases[key]) as (page, _):
                    answers[key][selector] = click(page, selector)
        send({"results": answers, "chromium": chrome.version})
        chrome.close()


def serve_desk():
    from .desktop import Desk, ocr

    Path("/tmp/.X11-unix").mkdir(mode=0o700, exist_ok=True)
    display = subprocess.Popen(
        ["Xvfb", "-displayfd", "1", "-screen", "0", "800x500x24", "-nolisten", "tcp"],
        stdout=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
    )
    try:
        number = int(display.stdout.readline())
        os.environ["DISPLAY"] = ":" + str(number)
        app = None
        for line in sys.stdin:
            request = json.loads(line)
            if "task" in request:
                if app:
                    app.root.destroy()
                app = Desk(request["task"])
                count = 0
            else:
                if not app or count >= 7 or app.committed:
                    raise ValueError("Closed episode")
                app.act(request["action"])
                count += 1
            frame = app.observe()
            result = {"png": frame}
            if request.get("ocr"):
                result["words"] = ocr()
            if app.committed or count == 7:
                result.update(verdict=app.verdict(), saved=app.committed)
            send(result)
    finally:
        display.terminate()
        display.wait(timeout=5)


if __name__ == "__main__":
    send(isolation())
    if sys.argv[1:] == ["replay"]:
        replay(json.loads(sys.stdin.readline()))
    elif sys.argv[1:] == ["desktop"]:
        serve_desk()
    else:
        raise ValueError("Unknown mode")
