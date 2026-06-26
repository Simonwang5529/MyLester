from __future__ import annotations

import plistlib
from types import SimpleNamespace

from scripts import manage_buyday_same_start_collector as manager


def test_write_plist_uses_same_start_observation_command(tmp_path, monkeypatch) -> None:
    plist_path = tmp_path / "LaunchAgents" / "com.mypeice.buyday-same-start.plist"
    stdout_log = tmp_path / "logs" / "out.log"
    stderr_log = tmp_path / "logs" / "err.log"
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".env").write_text(
        "\n".join(
            [
                "DIGEST_SMTP_HOST=smtp.gmail.com",
                "DIGEST_SMTP_USER=sender@example.com",
                "DIGEST_SMTP_PASS=app-password",
                "SHADOW_TRADE_EMAIL_ENABLED=1",
                "SHADOW_TRADE_EMAIL_TO=alerts@example.com",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(manager, "ROOT", root)
    monkeypatch.setattr(manager, "PLIST_PATH", plist_path)
    monkeypatch.setattr(manager, "STDOUT_LOG", stdout_log)
    monkeypatch.setattr(manager, "STDERR_LOG", stderr_log)
    for key in manager.EMAIL_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)

    manager.write_plist()

    payload = plistlib.loads(plist_path.read_bytes())
    assert payload["Label"] == "com.mypeice.buyday-same-start"
    assert payload["ProgramArguments"][-3:] == [
        str(manager.ROOT / "scripts" / "run_buyday_entry_same_start_observation.py"),
        "--wait-until-open",
        "--repeat-until-close",
    ]
    assert payload["EnvironmentVariables"]["PYTHONPATH"] == ".:src"
    assert payload["EnvironmentVariables"]["SHADOW_TRADE_EMAIL_ENABLED"] == "1"
    assert payload["EnvironmentVariables"]["SHADOW_TRADE_EMAIL_TO"] == "alerts@example.com"
    assert payload["EnvironmentVariables"]["DIGEST_SMTP_USER"] == "sender@example.com"
    assert payload["EnvironmentVariables"]["DIGEST_SMTP_PASS"] == "app-password"
    assert payload["RunAtLoad"] is True
    assert payload["StandardOutPath"] == str(stdout_log)
    assert payload["StandardErrorPath"] == str(stderr_log)
    assert payload["WorkingDirectory"] == str(manager.ROOT)


def test_start_bootstraps_and_kickstarts_launchagent(tmp_path, monkeypatch) -> None:
    calls: list[tuple[list[str], bool]] = []
    monkeypatch.setattr(manager, "PLIST_PATH", tmp_path / "agent.plist")
    monkeypatch.setattr(manager, "STDOUT_LOG", tmp_path / "logs" / "out.log")
    monkeypatch.setattr(manager, "STDERR_LOG", tmp_path / "logs" / "err.log")

    def fake_run(cmd: list[str], *, check: bool = True):
        calls.append((cmd, check))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(manager, "_run", fake_run)

    manager.start()

    assert calls == [
        (["launchctl", "bootstrap", manager._domain(), str(manager.PLIST_PATH)], False),
        (["launchctl", "kickstart", "-k", manager._service()], False),
    ]


def test_status_returns_launchctl_error_text(monkeypatch) -> None:
    def fake_run(cmd: list[str], *, check: bool = True):
        assert cmd == ["launchctl", "print", manager._service()]
        assert check is False
        return SimpleNamespace(returncode=113, stdout="", stderr="service not found")

    monkeypatch.setattr(manager, "_run", fake_run)

    assert manager.status() == "service not found"
