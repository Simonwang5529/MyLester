#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import plistlib
import subprocess
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
LABEL = "com.mypeice.buyday-same-start"
PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
STDOUT_LOG = ROOT / "runtime" / "logs" / "buyday_same_start_launchagent.log"
STDERR_LOG = ROOT / "runtime" / "logs" / "buyday_same_start_launchagent.err"
EMAIL_ENV_KEYS = (
    "DIGEST_SMTP_HOST",
    "DIGEST_SMTP_PORT",
    "DIGEST_SMTP_USER",
    "DIGEST_SMTP_PASS",
    "SHADOW_TRADE_EMAIL_ENABLED",
    "SHADOW_TRADE_EMAIL_TO",
    "SHADOW_TRADE_EMAIL_BLOCKED_TICKERS",
)


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _service() -> str:
    return f"{_domain()}/{LABEL}"


def _load_dotenv_values(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        clean = line.strip()
        if not clean or clean.startswith("#") or "=" not in clean:
            continue
        key, value = clean.split("=", 1)
        key = key.strip()
        if key not in EMAIL_ENV_KEYS:
            continue
        value = value.strip().strip("\"'")
        values[key] = value
    return values


def _collector_environment() -> dict[str, str]:
    env = {"PYTHONPATH": ".:src"}
    dotenv_values = _load_dotenv_values(ROOT / ".env")
    for key in EMAIL_ENV_KEYS:
        value = os.getenv(key) or dotenv_values.get(key)
        if value:
            env[key] = value
    return env


def _plist_payload() -> dict[str, Any]:
    return {
        "Label": LABEL,
        "ProgramArguments": [
            str(ROOT / ".venv" / "bin" / "python"),
            "-u",
            str(ROOT / "scripts" / "run_buyday_entry_same_start_observation.py"),
            "--wait-until-open",
            "--repeat-until-close",
        ],
        "EnvironmentVariables": _collector_environment(),
        "RunAtLoad": True,
        "StandardOutPath": str(STDOUT_LOG),
        "StandardErrorPath": str(STDERR_LOG),
        "WorkingDirectory": str(ROOT),
    }


def write_plist() -> None:
    PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    STDOUT_LOG.parent.mkdir(parents=True, exist_ok=True)
    with PLIST_PATH.open("wb") as fh:
        plistlib.dump(_plist_payload(), fh, sort_keys=False)


def _run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, check=check, capture_output=True, text=True)


def stop() -> None:
    _run(["launchctl", "bootout", _domain(), str(PLIST_PATH)], check=False)


def start() -> None:
    write_plist()
    result = _run(["launchctl", "bootstrap", _domain(), str(PLIST_PATH)], check=False)
    if result.returncode != 0 and "Bootstrap failed: 5" not in (result.stderr or ""):
        raise RuntimeError(result.stderr or result.stdout or "launchctl bootstrap failed")
    _run(["launchctl", "kickstart", "-k", _service()], check=False)


def restart() -> None:
    stop()
    start()


def status() -> str:
    result = _run(["launchctl", "print", _service()], check=False)
    if result.returncode != 0:
        return (result.stderr or result.stdout or "not loaded").strip()
    return result.stdout


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage the buyday same-start LaunchAgent collector.")
    parser.add_argument("action", choices=("install", "start", "restart", "stop", "status"))
    args = parser.parse_args()
    if args.action == "install":
        write_plist()
        print(f"installed {PLIST_PATH}")
    elif args.action == "start":
        start()
        print(status())
    elif args.action == "restart":
        restart()
        print(status())
    elif args.action == "stop":
        stop()
        print(f"stopped {LABEL}")
    elif args.action == "status":
        print(status())


if __name__ == "__main__":
    main()
