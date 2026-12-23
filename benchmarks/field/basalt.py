"""Run one checksummed pack on a private loopback port. No network model providers."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from .capture import ROOT, digest, encode, load
from .inference import CONFIG, PROMPT, LLMRootCauseEngine, measure, predict, rules

PACKS = {p["id"]: p for p in json.loads((ROOT / "packs.json").read_bytes())}
OPTIONS = [
    "--max-context",
    "8192",
    "--max-running",
    "1",
    "--gpu",
    "0",
    "--kv",
    "fp16",
    "--vision",
    "dynamic",
    "--reproducible",
    "--vram-reserve-mib",
    "1280",
    "--reasoning-effort",
    "none",
    "--health-loading",
    "503",
]


@contextmanager
def energy():
    lib = ctypes.CDLL("nvml.dll" if os.name == "nt" else "libnvidia-ml.so.1")
    device = ctypes.c_void_p()
    if lib.nvmlInit_v2() != 0:
        raise RuntimeError("NVML unavailable")
    try:
        if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(device)):
            raise RuntimeError("Device 0 missing")

        def read():
            value = ctypes.c_uint64()
            if lib.nvmlDeviceGetTotalEnergyConsumption(device, ctypes.byref(value)):
                raise RuntimeError("Missing GPU energy counter")
            return value.value

        yield read
    finally:
        lib.nvmlShutdown()


@contextmanager
def serve(root: Path, out: Path, pack: dict):
    file = root / "models" / pack["file"]
    with file.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != pack["sha"]:
            raise ValueError(f"Pack mismatch: {file.name}")
    print("Verified", file.name, flush=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    exe = root / "bin" / ("basalt.exe" if os.name == "nt" else "basalt")
    py = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    cmd = [
        str(exe),
        "serve",
        str(file),
        "--python",
        str(py),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--alias",
        pack["alias"],
        *OPTIONS,
    ]
    env = {**os.environ, "PATH": str(exe.parent) + os.pathsep + os.environ["PATH"]}
    log = out / f"{pack['id']}-engine.log"
    with (
        log.open("wb") as sink,
        httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=120.0) as client,
    ):
        proc = subprocess.Popen(cmd, stdout=sink, stderr=subprocess.STDOUT, cwd=root, env=env)
        try:
            until = time.monotonic() + 210
            while time.monotonic() < until:
                if proc.poll() is not None:
                    raise RuntimeError(f"Basalt exited, see {log.name}")
                try:
                    if client.get("/health", timeout=3).status_code == 200:
                        ids = [entry["id"] for entry in client.get("/v1/models").json()["data"]]
                        if ids != [pack["alias"]]:
                            raise ValueError(f"Wrong pack alias: {ids}")
                        break
                except httpx.TransportError:
                    pass
                time.sleep(1)
            else:
                raise RuntimeError("Server did not become ready")
            print("Ready", pack["alias"], flush=True)
            yield client
        finally:
            if proc.poll() is None:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                        check=True,
                        stdout=subprocess.DEVNULL,
                    )
                else:
                    proc.terminate()
                proc.wait(timeout=20)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model", choices=["rules", *PACKS])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--desktop", action="store_true")
    args = parser.parse_args()
    target = args.out.resolve()
    target.mkdir(parents=True, exist_ok=True)
    model = args.model
    path = target / (model + ("-desktop" if args.desktop else "") + ".json")
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite a run: {path}")
    obs = load("observations.json")
    report = {"id": model, "dataset": digest(obs), "prompt": digest([PROMPT, CONFIG])}
    if model == "rules":
        if args.desktop:
            from .computer import run_desktop

            report = run_desktop(model, None, target)
        else:
            engine = LLMRootCauseEngine("heuristic")
            report["passes"] = measure(obs, lambda row: rules(row, engine), lambda: None)
    else:
        with serve(args.root.resolve(), target, PACKS[model]) as client, energy() as read:
            if args.desktop:
                from .computer import run_desktop

                report = run_desktop(model, client, target)
            else:
                report["passes"] = measure(
                    obs, lambda row: predict(client, PACKS[model]["alias"], row), read
                )
            report.update(pack=PACKS[model]["sha"], options=OPTIONS)
    with path.open("xb") as output:
        output.write(encode(report))
    print("Recorded", path.name)


if __name__ == "__main__":
    main()
