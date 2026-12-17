"""scripts/run.py: the cross-platform replacement for the Makefile."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def load_run():
    spec = importlib.util.spec_from_file_location("campuspilot_run", ROOT / "scripts" / "run.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = load_run()

# Makefile targets that are deliberately not in run.py (need Docker, git or the uv CLI directly).
MAKE_ONLY = {"help", "docker-build", "docker-run", "lock", "secrets-check"}


def make_targets() -> set[str]:
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    return set(re.findall(r"^([a-z][a-z-]*):", text, flags=re.MULTILINE))


def test_every_make_target_has_a_run_command() -> None:
    missing = make_targets() - MAKE_ONLY - set(run.COMMANDS)
    assert not missing, f"add these to scripts/run.py or MAKE_ONLY: {sorted(missing)}"


def test_venv_python_path_per_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "IS_WINDOWS", True)
    assert run.venv_python().parts[-3:] == (".venv", "Scripts", "python.exe")
    monkeypatch.setattr(run, "IS_WINDOWS", False)
    assert run.venv_python().parts[-3:] == (".venv", "bin", "python")


def test_servers_bind_to_localhost_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "need_venv", lambda: Path("python"))
    monkeypatch.setattr(run, "tool", lambda name: name)
    api = run.api_cmd(8000)
    web = run.web_cmd(3000)
    assert api[api.index("--host") + 1] == "127.0.0.1"
    assert web[web.index("--hostname") + 1] == "127.0.0.1"


def test_parser_accepts_ports_and_smoke_args() -> None:
    parser = run.build_parser()
    args = parser.parse_args(["mock-dev", "--api-port", "8100", "--web-port", "3200"])
    assert (args.api_port, args.web_port) == (8100, 3200)
    args = parser.parse_args(["smoke-hosted", "https://api.example", "--origin", "https://ui"])
    assert (args.url, args.origin) == ("https://api.example", "https://ui")


def test_missing_tool_exits_with_a_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run.shutil, "which", lambda _: None)
    with pytest.raises(SystemExit, match="was not found on PATH"):
        run.tool("npm")


def test_help_runs(capsys: pytest.CaptureFixture[str]) -> None:
    run.main(["help"])
    assert "mock-dev" in capsys.readouterr().out
