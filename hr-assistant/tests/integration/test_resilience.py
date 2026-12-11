"""Failure-isolation tests. They stop, pause and restart DEV containers and restore them.
Never run against production. Run alone: uv run pytest -m resilience -p no:randomly"""

import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from tests.integration.helpers import (
    ASSISTANT_ADMIN,
    ASSISTANT_DB,
    NO_CONV,
    WebUser,
    api_token,
    direct_chat,
    psql,
)

pytestmark = [pytest.mark.integration, pytest.mark.resilience]
ROOT = Path(__file__).parents[3]
MAYA = "maya@northwind.example"


def sh(*args, cwd=None, timeout=300):
    return subprocess.run(
        list(args), capture_output=True, text=True, env=NO_CONV, cwd=cwd, timeout=timeout
    )


def wait_healthy(container, seconds=240):
    end = time.time() + seconds
    while time.time() < end:
        if (
            sh(
                "docker",
                "inspect",
                "-f",
                "{{if .State.Health}}{{.State.Health.Status}}{{end}}",
                container,
            ).stdout.strip()
            == "healthy"
        ):
            return
        time.sleep(3)
    raise AssertionError(f"{container} not healthy")


def horilla_works(user: WebUser) -> bool:
    login = httpx.get("http://localhost:8000/login/", timeout=10).status_code == 200
    dash = user.c.get("/my-dashboard/", follow_redirects=True).status_code == 200
    api = (
        httpx.post(
            "http://localhost:8000/api/v1/auth/login/",
            json={"username": MAYA, "password": "Northwind@2026"},
            timeout=10,
        ).status_code
        == 200
    )
    return login and dash and api


def test_fastapi_stopped_horilla_keeps_working():
    user = WebUser(MAYA)
    sh("docker", "stop", "hr-assistant-hr-assistant-1")
    try:
        assert horilla_works(user)
        r = user.ask("my leave balance")
        assert r.status_code == 503 and "not available" in r.json()["error"]
    finally:
        sh("docker", "start", "hr-assistant-hr-assistant-1")
        wait_healthy("hr-assistant-hr-assistant-1")
    assert user.ask("my leave balance").json()["intent"] == "my_leave_balance"


def test_assistant_database_unavailable():
    user = WebUser(MAYA)
    sh("docker", "stop", ASSISTANT_DB)  # the assistant's own PostgreSQL only
    try:
        body = user.ask("my leave balance").json()
        assert body["history_saved"] is False and "days of Annual Leave" in body["reply"]
        assert user.history().status_code == 502  # FastAPI 503, bridge hides details
        assert horilla_works(user)
        # Horilla's own database was never involved
        assert (
            sh("docker", "inspect", "-f", "{{.State.Running}}", "horilla-hr-db-1").stdout.strip()
            == "true"
        )
    finally:
        sh("docker", "start", ASSISTANT_DB)
        wait_healthy(ASSISTANT_DB)
    time.sleep(1)
    assert user.ask("my leave balance").json()["history_saved"] is True


def test_horilla_timeout_gives_controlled_error():
    token = api_token(MAYA)
    sh("docker", "pause", "horilla-hr-web-1")
    try:
        t = time.perf_counter()
        r = direct_chat(token, "my leave balance")
        took = time.perf_counter() - t
        assert r.status_code == 503 and took < 15
        assert (
            sh(
                "docker", "inspect", "-f", "{{.State.Health.Status}}", "hr-assistant-hr-assistant-1"
            ).stdout.strip()
            == "healthy"
        )
    finally:
        sh("docker", "unpause", "horilla-hr-web-1")


def test_horilla_unavailable_gives_controlled_error():
    token = api_token(MAYA)
    sh("docker", "stop", "horilla-hr-web-1")
    try:
        t = time.perf_counter()
        r = direct_chat(token, "my leave balance")
        # Stopped container: the name may still resolve, so this is a connect timeout (3 s) or refusal.
        assert r.status_code == 503 and r.json()["detail"] in (
            "Horilla cannot be reached right now.",
            "Horilla took too long to answer.",
        )
        assert time.perf_counter() - t < 15
        assert httpx.get("http://127.0.0.1:8100/health", timeout=5).status_code == 200
    finally:
        sh("docker", "start", "horilla-hr-web-1")
        wait_healthy("horilla-hr-web-1")


def test_pool_is_bounded_under_load():
    token = api_token(MAYA)
    peak = 0

    def fire(_):
        return direct_chat(token, "my leave balance").status_code

    with ThreadPoolExecutor(max_workers=30) as pool:
        futures = [pool.submit(fire, i) for i in range(60)]
        while not all(f.done() for f in futures):
            n = psql(
                ASSISTANT_ADMIN,
                "postgres",
                "select count(*) from pg_stat_activity where usename='ai_assistant'",
            ).stdout.strip()
            peak = max(peak, int(n or 0))
            time.sleep(0.2)
        codes = [f.result() for f in futures]
    assert peak <= 5, peak
    assert codes.count(200) >= 55, codes
    t = time.perf_counter()
    assert httpx.get("http://localhost:8000/login/", timeout=10).status_code == 200
    assert time.perf_counter() - t < 5


def test_docker_restart_without_ide():
    sh("docker", "compose", "down", cwd=ROOT / "hr-assistant")
    sh("docker", "compose", "restart", "web", cwd=ROOT / "horilla-hr")
    wait_healthy("horilla-hr-web-1")
    sh("docker", "compose", "up", "-d", cwd=ROOT / "hr-assistant")
    wait_healthy("hr-assistant-hr-assistant-1")
    secret_len = sh(
        "docker", "exec", "horilla-hr-web-1", "sh", "-c", "echo ${#ASSISTANT_SHARED_SECRET}"
    ).stdout.strip()
    assert int(secret_len) >= 32
    assert WebUser(MAYA).ask("hello").json()["reply"].startswith("Hello Maya")


def test_missing_configuration_is_reported_clearly():
    r = sh(
        "docker",
        "compose",
        "run",
        "--rm",
        "--no-deps",
        "-e",
        "ASSISTANT_SHARED_SECRET=",
        "-e",
        "ASSISTANT_DATABASE_URL=",
        "hr-assistant",
        "python",
        "-c",
        "from app.core.config import get_settings; get_settings()",
        cwd=ROOT / "hr-assistant",
    )
    assert r.returncode != 0
    assert "configuration is incomplete" in r.stderr and "ASSISTANT_SHARED_SECRET" in r.stderr


def test_llm_dependency_confined_to_the_provider():
    """Phase 2: the Anthropic SDK is imported in exactly one module, app/llm/provider.py, so an
    LLM outage or a missing key can only reach the assistant through that module, whose errors
    fall back to the rules (the runtime side is test_claude_live's key-removed test)."""
    import ast

    app_dir = ROOT / "hr-assistant" / "app"
    importers = set()
    for path in app_dir.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            if any(n == "anthropic" or n.startswith("anthropic.") for n in names):
                importers.add(path.relative_to(app_dir).as_posix())
    assert importers == {"llm/provider.py"}, importers


def test_logout_works_while_the_assistant_is_stopped():
    user = WebUser(MAYA)
    sh("docker", "stop", "hr-assistant-hr-assistant-1")
    try:
        started = time.time()
        user.logout()
        assert time.time() - started < 8
        assert user.c.get("/employee/employee-profile/").status_code == 302
    finally:
        sh("docker", "start", "hr-assistant-hr-assistant-1")
        wait_healthy("hr-assistant-hr-assistant-1")
