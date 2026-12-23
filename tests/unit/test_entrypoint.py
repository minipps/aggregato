from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

import yaml
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware


def test_container_entrypoint_explicitly_scopes_forwarded_headers() -> None:
    root = Path(__file__).parents[2]
    entrypoint = (root / "docker" / "entrypoint.sh").read_text(encoding="utf-8")

    assert "--proxy-headers" in entrypoint
    assert "--loop asyncio" in entrypoint
    assert '--forwarded-allow-ips "${AGGREGATO_FORWARDED_ALLOW_IPS:-127.0.0.1}"' in entrypoint


def test_compose_trusts_its_own_frontend_to_name_the_client() -> None:
    """Otherwise every client is the frontend container, and they share one failed-login limit."""
    root = Path(__file__).parents[2]
    compose = yaml.safe_load((root / "docker" / "compose.yml").read_text(encoding="utf-8"))
    setting = compose["services"]["aggregato"]["environment"]["AGGREGATO_FORWARDED_ALLOW_IPS"]
    trusted = setting.removeprefix("${AGGREGATO_FORWARDED_ALLOW_IPS:-").removesuffix("}")

    hosts = ProxyHeadersMiddleware(AsyncMock(), trusted_hosts=trusted).trusted_hosts
    assert "172.18.0.3" in hosts
    assert "203.0.113.7" not in hosts


def test_deployment_examples_expose_quota_and_proxy_settings() -> None:
    root = Path(__file__).parents[2]
    env_example = (root / ".env.example").read_text(encoding="utf-8")
    compose = (root / "docker" / "compose.yml").read_text(encoding="utf-8")

    for setting in (
        "AGGREGATO_IMPORT_QUOTA_BYTES",
        "AGGREGATO_IMPORT_TOTAL_QUOTA_BYTES",
        "AGGREGATO_FORWARDED_ALLOW_IPS",
    ):
        assert setting in env_example
        assert setting in compose


def _run_entrypoint(tmp_path: Path, worker: str, *, seconds: int) -> list[str]:
    """Run the entrypoint on a simulated clock, with ``worker`` as the scheduler's script.

    ``sleep`` moves the clock instead of waiting, and stops the container after ``seconds`` of it.
    """
    commands = {
        "date": 'cat "$STATE/clock"',
        "sleep": 'echo $(($(cat "$STATE/clock") + $1)) > "$STATE/clock"\n'
        f'[ "$(cat "$STATE/clock")" -lt {seconds} ] || kill -TERM $PPID',
        "uvicorn": "exec tail -f /dev/null",
        "python": 'starts=$(($(cat "$STATE/starts") + 1)); echo $starts > "$STATE/starts"\n'
        + worker,
    }
    for name, script in commands.items():
        command = tmp_path / name
        command.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
        command.chmod(0o755)
    (tmp_path / "clock").write_text("0\n", encoding="utf-8")
    (tmp_path / "starts").write_text("0\n", encoding="utf-8")
    finished = subprocess.run(  # noqa: S603 - our own script
        ["/bin/sh", str(Path(__file__).parents[2] / "docker" / "entrypoint.sh")],
        env={"PATH": f"{tmp_path}:{os.environ['PATH']}", "STATE": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return [line for line in finished.stderr.splitlines() if line.startswith("scheduler")]


def test_a_scheduler_that_keeps_failing_is_restarted_less_and_less_often(tmp_path: Path) -> None:
    messages = _run_entrypoint(tmp_path, "exit 1", seconds=1000)

    delays = [5, 10, 20, 40, 80, 160, 300, 300]
    assert messages[:8] == [f"scheduler exited; restarting in {delay}s" for delay in delays]


def test_a_scheduler_that_had_been_working_is_restarted_promptly(tmp_path: Path) -> None:
    third_start_works = (
        '[ $starts = 3 ] || exit 1\nuntil [ "$(cat "$STATE/clock")" -gt 400 ]; do :; done\nexit 1'
    )
    messages = _run_entrypoint(tmp_path, third_start_works, seconds=430)

    delays = [5, 10, 5, 10]
    assert messages[:4] == [f"scheduler exited; restarting in {delay}s" for delay in delays]


def test_compose_always_runs_a_frontend_and_dev_selects_hot_reload_target() -> None:
    root = Path(__file__).parents[2]
    base = yaml.safe_load((root / "docker" / "compose.yml").read_text(encoding="utf-8"))
    dev = yaml.safe_load((root / "docker" / "compose.dev.yml").read_text(encoding="utf-8"))

    assert set(base["services"]) == {"aggregato", "frontend"}
    assert base["services"]["aggregato"]["expose"] == ["8000"]
    assert "ports" not in base["services"]["aggregato"]
    assert base["services"]["frontend"]["image"].startswith("ghcr.io/minipps/aggregato-frontend:")
    assert base["services"]["frontend"]["ports"] == ["${AGGREGATO_FRONTEND_PORT:-8000}:80"]

    dev_frontend = dev["services"]["frontend"]
    assert dev_frontend["build"]["target"] == "development"
    assert dev_frontend["command"][-1] == "80"
    assert "../frontend:/app" in dev_frontend["volumes"]
