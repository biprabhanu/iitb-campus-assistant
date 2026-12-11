#!/usr/bin/env python3
"""Cross-platform developer commands for CampusPilot (Windows, Linux and macOS).

The same commands as the Makefile, without needing `make` or a POSIX shell. Standard library
only, so it runs with any Python 3.12+ before `setup` has created the API virtual environment.

    python scripts/run.py setup            # API venv (uv) + web deps (npm) + Playwright Chromium
    python scripts/run.py mock-dev         # API + UI with the scripted fake model, no tunnel
    python scripts/run.py dev              # API + UI with the real model (needs the tunnel)
    python scripts/run.py test             # every offline test and linter (same as `make test`)
    python scripts/run.py help             # list every command

Everything binds to 127.0.0.1. Ctrl+C stops the API and the UI together, including the
processes they spawned.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
WEB_DIR = ROOT / "apps" / "web"
IS_WINDOWS = os.name == "nt"
TUNNEL_URL = "http://127.0.0.1:11500/api/tags"


# ---------- helpers ----------


def venv_python() -> Path:
    """The API venv's Python: Scripts\\python.exe on Windows, bin/python elsewhere."""
    sub = ("Scripts", "python.exe") if IS_WINDOWS else ("bin", "python")
    return API_DIR.joinpath(".venv", *sub)


def tool(name: str) -> str:
    """Full path of a program on PATH. On Windows this finds npm.cmd / npx.cmd as well."""
    found = shutil.which(name)
    if found is None:
        sys.exit(f"error: `{name}` was not found on PATH. See README, 'How to run'.")
    return found


def need_venv() -> Path:
    py = venv_python()
    if not py.is_file():
        sys.exit("error: the API environment is missing. Run: python scripts/run.py setup")
    return py


def run(cmd: list[str], cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    """Run one command; stop with its exit code if it fails."""
    print(f"$ {' '.join(cmd)}", flush=True)
    code = subprocess.call(cmd, cwd=cwd, env={**os.environ, **(env or {})})  # noqa: S603
    if code != 0:
        sys.exit(code)


def start(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> subprocess.Popen:
    """Start a long-running process in its own process group so it can be stopped as a tree."""
    print(f"$ {' '.join(cmd)}", flush=True)
    kwargs: dict = {}
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, cwd=cwd, env={**os.environ, **(env or {})}, **kwargs)  # noqa: S603


def stop_tree(proc: subprocess.Popen) -> None:
    """Stop a process and everything it spawned (uvicorn reloader, next dev workers)."""
    if proc.poll() is not None:
        return
    if IS_WINDOWS:
        subprocess.call(  # noqa: S603
            [tool("taskkill"), "/T", "/F", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        if not IS_WINDOWS:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.kill()


def _interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def run_together(procs: list[subprocess.Popen]) -> None:
    """Wait until one process exits or Ctrl+C is pressed, then stop all of them.

    The children run in their own process groups, so a terminal's Ctrl+C reaches only this
    script. A plain `kill` (SIGTERM), closing the terminal (SIGHUP) or Ctrl+Break on Windows
    are turned into the same clean stop, so no server is left running in the background.
    """
    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _interrupt)
    code = 0
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(0.5)
        code = next(p.returncode for p in procs if p.poll() is not None) or 0
    except KeyboardInterrupt:
        print("\nStopping...", flush=True)
    finally:
        for p in procs:
            stop_tree(p)
    sys.exit(code)


# ---------- commands ----------


def cmd_setup_api(_: argparse.Namespace) -> None:
    run(
        [tool("uv"), "sync", "--frozen", "--extra", "dev", "--extra", "pdf", "--python", "3.12"],
        cwd=API_DIR,
        env={"UV_PROJECT_ENVIRONMENT": ".venv"},
    )


def cmd_setup_web(_: argparse.Namespace) -> None:
    run([tool("npm"), "install"], cwd=WEB_DIR)
    run([tool("npx"), "playwright", "install", "chromium"], cwd=WEB_DIR)


def cmd_setup(args: argparse.Namespace) -> None:
    cmd_setup_api(args)
    cmd_setup_web(args)


def api_cmd(port: int) -> list[str]:
    return [
        str(need_venv()),
        "-m",
        "uvicorn",
        "campuspilot.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--reload",
    ]


def web_cmd(port: int) -> list[str]:
    return [tool("npm"), "run", "dev", "--", "--hostname", "127.0.0.1", "--port", str(port)]


def cmd_api(args: argparse.Namespace) -> None:
    run_together([start(api_cmd(args.api_port), cwd=API_DIR)])


def cmd_web(args: argparse.Namespace) -> None:
    run_together([start(web_cmd(args.web_port), cwd=WEB_DIR)])


def cmd_dev(args: argparse.Namespace, extra_env: dict[str, str] | None = None) -> None:
    run_together(
        [
            start(api_cmd(args.api_port), cwd=API_DIR, env=extra_env),
            start(web_cmd(args.web_port), cwd=WEB_DIR),
        ]
    )


def cmd_mock_dev(args: argparse.Namespace) -> None:
    run([str(need_venv()), "scripts/build_demo_index.py", "--if-missing"])
    cmd_dev(args, extra_env={"CAMPUSPILOT_MOCK_LLM": "true"})


def cmd_test_api(_: argparse.Namespace) -> None:
    py = str(need_venv())
    run([py, "-m", "pytest", "-q"], cwd=API_DIR)
    run([py, "-m", "ruff", "check", ".", "../../scripts"], cwd=API_DIR)
    run([py, "-m", "ruff", "format", "--check", ".", "../../scripts"], cwd=API_DIR)


def cmd_test_web(_: argparse.Namespace) -> None:
    npm, npx = tool("npm"), tool("npx")
    run([npm, "run", "lint"], cwd=WEB_DIR)
    run([npx, "tsc", "--noEmit"], cwd=WEB_DIR)
    run([npm, "run", "build"], cwd=WEB_DIR)
    run([npx, "playwright", "test"], cwd=WEB_DIR)


def cmd_test(args: argparse.Namespace) -> None:
    cmd_test_api(args)
    cmd_test_web(args)


def cmd_lint(_: argparse.Namespace) -> None:
    run([str(need_venv()), "-m", "ruff", "check", ".", "../../scripts"], cwd=API_DIR)
    run([tool("npm"), "run", "lint"], cwd=WEB_DIR)


def cmd_fmt(_: argparse.Namespace) -> None:
    py = str(need_venv())
    run([py, "-m", "ruff", "format", ".", "../../scripts"], cwd=API_DIR)
    run([py, "-m", "ruff", "check", "--fix", ".", "../../scripts"], cwd=API_DIR)


def script(name: str, *extra: str, cwd: Path = ROOT) -> None:
    path = ROOT / "scripts" / name
    run([str(need_venv()), str(path), *extra], cwd=cwd)


def cmd_ingest(_: argparse.Namespace) -> None:
    script("ingest.py", "--all-approved")


def cmd_ingest_dry(_: argparse.Namespace) -> None:
    script("ingest.py", "--all-approved", "--dry-run")


def cmd_reindex(_: argparse.Namespace) -> None:
    script("reindex.py")


def cmd_moodle_check(_: argparse.Namespace) -> None:
    script("moodle_check.py")


def cmd_asc_check(_: argparse.Namespace) -> None:
    script("asc_check.py", cwd=API_DIR)


def cmd_mail_login(_: argparse.Namespace) -> None:
    script("mail_login.py")


def cmd_acceptance(_: argparse.Namespace) -> None:
    script("acceptance_check.py")


def cmd_e2e(_: argparse.Namespace) -> None:
    run([tool("npx"), "playwright", "test"], cwd=WEB_DIR)


def cmd_screenshots(_: argparse.Namespace) -> None:
    run(
        [tool("npx"), "playwright", "test", "--project=screenshots"],
        cwd=WEB_DIR,
        env={"SCREENSHOTS": "1"},
    )


def cmd_smoke_hosted(args: argparse.Namespace) -> None:
    extra = ["--origin", args.origin] if args.origin else []
    script("smoke_hosted.py", args.url, *extra)


def tunnel_up() -> bool:
    try:
        with urllib.request.urlopen(TUNNEL_URL, timeout=5):  # noqa: S310 - fixed local URL
            return True
    except (urllib.error.URLError, OSError):
        return False


def cmd_tunnel_check(_: argparse.Namespace) -> None:
    if tunnel_up():
        print("tunnel: up")
    else:
        print("tunnel: DOWN (open it with: ssh -fN passpoli-llm; on Windows: ssh -N passpoli-llm)")


COMMANDS = {
    "setup": (cmd_setup, "Install the API (uv venv) and the web UI (npm) dependencies"),
    "setup-api": (cmd_setup_api, "Create apps/api/.venv with Python 3.12 and install the API"),
    "setup-web": (cmd_setup_web, "Install web dependencies and the Playwright Chromium browser"),
    "dev": (cmd_dev, "Start the API and the web UI together (real model; needs the tunnel)"),
    "mock-dev": (cmd_mock_dev, "Like dev, but with the scripted fake model (no tunnel needed)"),
    "api": (cmd_api, "Start only the API on 127.0.0.1"),
    "web": (cmd_web, "Start only the web UI on 127.0.0.1"),
    "test": (cmd_test, "Run every offline test and linter"),
    "test-api": (cmd_test_api, "pytest + ruff for the API"),
    "test-web": (cmd_test_web, "Lint, type-check, build and Playwright smoke test for the UI"),
    "lint": (cmd_lint, "ruff + eslint"),
    "fmt": (cmd_fmt, "Auto-format Python code"),
    "ingest": (cmd_ingest, "Fetch and index all approved sources (polite, slow on purpose)"),
    "ingest-dry": (cmd_ingest_dry, "Show what ingestion would fetch, without fetching"),
    "reindex": (cmd_reindex, "Rebuild chunks and the FTS5 index from saved raw files"),
    "moodle-check": (cmd_moodle_check, "Live read-only check of your Moodle link"),
    "asc-check": (cmd_asc_check, "Live read-only ASC check (counts only; campus or VPN)"),
    "mail-login": (cmd_mail_login, "Save your webmail login in the OS credential store"),
    "acceptance": (cmd_acceptance, "Live acceptance check against the local model"),
    "e2e": (cmd_e2e, "Playwright smoke test only"),
    "screenshots": (cmd_screenshots, "Regenerate docs/screenshots with Playwright"),
    "smoke-hosted": (cmd_smoke_hosted, "Smoke-test a hosted API: smoke-hosted URL [--origin O]"),
    "tunnel-check": (cmd_tunnel_check, "Is the model tunnel up?"),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python scripts/run.py", description=__doc__.split("\n")[0]
    )
    sub = parser.add_subparsers(dest="command", metavar="command")
    sub.add_parser("help", help="List every command")
    for name, (_, text) in COMMANDS.items():
        p = sub.add_parser(name, help=text, description=text)
        if name in {"dev", "mock-dev", "api", "web"}:
            p.add_argument("--api-port", type=int, default=8000)
            p.add_argument("--web-port", type=int, default=3000)
        if name == "smoke-hosted":
            p.add_argument("url")
            p.add_argument("--origin")
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in (None, "help"):
        parser.print_help()
        return
    COMMANDS[args.command][0](args)


if __name__ == "__main__":
    main()
