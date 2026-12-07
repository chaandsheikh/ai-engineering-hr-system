"""Real-service helpers. Uses the seeded Northwind accounts and the local stacks only."""

import os
import re
import subprocess
from pathlib import Path

import httpx

HORILLA = "http://localhost:8000"
ASSISTANT = "http://127.0.0.1:8100"
PASSWORD = "Northwind@2026"
ENV = dict(
    line.split("=", 1)
    for line in (Path(__file__).parents[2] / ".env").read_text(encoding="utf-8").splitlines()
    if "=" in line and not line.startswith("#")
)
SECRET = ENV["ASSISTANT_SHARED_SECRET"]
NO_CONV = {**os.environ, "MSYS_NO_PATHCONV": "1"}


def api_token(email: str) -> str:
    r = httpx.post(
        f"{HORILLA}/api/v1/auth/login/", json={"username": email, "password": PASSWORD}, timeout=20
    )
    r.raise_for_status()
    return r.json()["access"]


def horilla_get(token: str, path: str) -> httpx.Response:
    return httpx.get(
        f"{HORILLA}/api/v1{path}", headers={"Authorization": f"Bearer {token}"}, timeout=20
    )


def direct_chat(
    token: str | None, message: str, secret: str | None = SECRET, extra_headers=None, body=None
):
    headers = {}
    if secret is not None:
        headers["X-Assistant-Secret"] = secret
    if token is not None:
        headers["X-Horilla-Token"] = token
    headers.update(extra_headers or {})
    return httpx.post(
        f"{ASSISTANT}/v1/chat", json=body or {"message": message}, headers=headers, timeout=30
    )


class WebUser:
    """A browser-like Horilla session: sign in through the login page, then use the AI bridge."""

    def __init__(self, email: str | None = None, session_cookie: str | None = None):
        self.c = httpx.Client(base_url=HORILLA, follow_redirects=False, timeout=30)
        if session_cookie:
            self.c.cookies.set("sessionid", session_cookie)
        else:
            self.c.get("/login/")
            r = self.c.post(
                "/login/",
                data={
                    "username": email,
                    "password": PASSWORD,
                    "csrfmiddlewaretoken": self.c.cookies["csrftoken"],
                },
                headers={"Referer": f"{HORILLA}/login/"},
            )
            assert r.status_code == 302 and "sessionid" in self.c.cookies, (
                f"login failed for {email}"
            )
        page = self.c.get("/employee/employee-profile/", follow_redirects=True)
        self.page_html = page.text
        m = re.search(r'data-csrf="([^"]+)"', page.text)
        self.csrf = m.group(1) if m else self.c.cookies.get("csrftoken", "")

    def ask(self, message: str) -> httpx.Response:
        return self.c.post(
            "/ai-assistant/ask/",
            json={"message": message},
            headers={"X-CSRFToken": self.csrf, "Referer": f"{HORILLA}/"},
        )

    def say(self, audio: bytes, content_type: str = "audio/webm;codecs=opus") -> httpx.Response:
        """A recorded question through the voice bridge, like the panel's mic button."""
        return self.c.post(
            "/ai-assistant/voice/",
            content=audio,
            headers={
                "Content-Type": content_type,
                "X-CSRFToken": self.csrf,
                "Referer": f"{HORILLA}/",
            },
        )

    def history(self) -> httpx.Response:
        return self.c.get("/ai-assistant/history/")

    def logout(self) -> None:
        self.c.get("/logout/", follow_redirects=True)


def django_shell(code: str) -> str:
    """Run code inside the web process environment (real SECRET_KEY), return stdout."""
    cmd = [
        "docker",
        "exec",
        "-i",
        "horilla-hr-web-1",
        "sh",
        "-c",
        'SECRET_KEY="$(cat /app/media/.generated_secret_key)" python manage.py shell',
    ]
    out = subprocess.run(cmd, input=code, capture_output=True, text=True, env=NO_CONV, timeout=120)
    return out.stdout.strip().splitlines()[-1] if out.stdout.strip() else out.stderr[-400:]


ASSISTANT_DB = "hr-assistant-assistant-db-1"  # hr-assistant's own PostgreSQL
HORILLA_DB = "horilla-hr-db-1"  # Horilla's PostgreSQL (read-only checks only)
ASSISTANT_ADMIN = "assistant_admin"  # admin of the assistant instance (local socket)


def psql(
    user: str,
    db: str,
    sql: str,
    password: str | None = None,
    container: str = ASSISTANT_DB,
) -> subprocess.CompletedProcess:
    cmd = ["docker", "exec"]
    env = dict(NO_CONV)
    if password:
        cmd += ["-e", "PGPASSWORD"]
        env["PGPASSWORD"] = password
    host = (
        ["-h", "127.0.0.1"] if password else []
    )  # TCP needs the password; the socket trusts local admin
    cmd += [container, "psql", *host, "-U", user, "-d", db, "-Atc", sql]
    return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=60)


def db_password() -> str:
    return ENV["ASSISTANT_DB_PASSWORD"]
