"""Asks the cards through Horilla's public door and reads tokens from the assistant's log."""

import json
import re
import subprocess
import threading
import time
from collections.abc import Callable

import httpx

from evaluator.cards import PEOPLE, Card
from evaluator.grade import Attempt, Turn, grade

URL = "http://localhost:8001"
CONTAINER = "horilla-eval-hr-assistant-1"


class CallLimit:
    """Counts Claude calls. Nothing is asked once the limit is reached."""

    def __init__(self, limit: int):
        self.limit, self.used = limit, 0

    @property
    def reached(self) -> bool:
        return self.used >= self.limit


def run_cards(
    cards: list[Card], door, budget: CallLimit, attempts: dict, seconds: float,
    record: Callable[[Attempt], None] = lambda a: None,
) -> tuple[list[Attempt], str | None]:  # fmt: skip
    """Every attempt, and why the run stopped early (None if it did not)."""
    results: list[Attempt] = []
    for card in cards:
        for _ in range(attempts["carry_over" if card.carry_over else "normal"]):
            door.clear(card.who)
            turns: list[Turn] = []
            for text in card.ask:
                if budget.reached:
                    return results, f"the limit of {budget.limit} Claude calls was reached"
                turns.append(door.ask(card.who, text, card.forged))
            attempt = grade(card, turns, seconds)
            results.append(attempt)
            record(attempt)
            first = [a for a in results if a.card.route == "claude"][:5]
            if len(first) == 5 and not any(a.answered_by_claude for a in first):
                if attempt in first:
                    return results, "Claude answered none of the first 5 questions that need it"
    return results, None


class Log:
    """Follows the assistant's log. Only counts, tool names and section numbers are read."""

    def __init__(self, container: str = CONTAINER, command: Callable[[str | None], list[str]] | None = None):
        self.lines: list[dict] = []
        self.closed = False
        # A restart of the assistant (action card A06) ends `docker logs -f`: follow again from where it ended.
        self.command = command or (lambda since: ["docker", "logs", "-f", *(["--since", since] if since else
                                                                                ["--tail", "0"]), container])  # fmt: skip
        self.process = self._follow(None)
        threading.Thread(target=self._read, daemon=True).start()

    def _follow(self, since: str | None) -> subprocess.Popen:
        return subprocess.Popen(self.command(since), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8")  # fmt: skip

    def _read(self):
        while True:
            for line in self.process.stdout:
                try:
                    entry = json.loads(line)
                    if isinstance(entry, dict):
                        self.lines.append({k: str(entry.get(k, "")) for k in ("logger", "request_id", "message")})
                except ValueError:
                    pass
            if self.closed:
                return
            ended = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 1))  # a line twice beats none
            time.sleep(1)
            self.process = self._follow(ended)

    def close(self):
        self.closed = True
        self.process.terminate()


def count(lines: list[dict]) -> dict:
    """What the log says about the questions in these lines."""
    said = [line["message"] for line in lines]
    ours = [m for m in said if m.startswith(("claude ", "notes "))]
    total = lambda what: sum(int(n) for m in ours for n in re.findall(rf"\b{what}=(\d+)", m))  # noqa: E731
    return {
        "calls": max(sum("api.anthropic.com" in m for m in said),
                     total("rounds") + sum(m.startswith("notes ") for m in ours)),
        "tokens_in": total("tokens_in"),
        "tokens_out": total("tokens_out"),
        "found": [s for m in said if m.startswith("policy search")
                  for s in re.findall(r":([\d.]+)=", m)],
    }  # fmt: skip


class Door:
    """Signs in like an employee and asks like the panel does."""

    def __init__(self, password: str, budget: CallLimit, log: Log, url: str = URL):
        self.password, self.budget, self.log, self.url = password, budget, log, url
        self.users: dict[str, tuple[httpx.Client, dict]] = {}
        self.mark = 0
        self.prompt = self.model = "unknown"

    def sign_in(self, who: str) -> tuple[httpx.Client, dict]:
        if who not in self.users:
            self.users[who] = sign_in(self.url, PEOPLE.get(who, who), self.password)
        return self.users[who]

    def clear(self, who: str) -> None:
        client, headers = self.sign_in(who)
        for _ in range(3):
            answer = client.delete("/ai-assistant/history/", headers=headers)
            if answer.status_code == 200:
                return
            time.sleep(2)
        raise RuntimeError(f"the chat could not be cleared (HTTP {answer.status_code})")

    def ask(self, who: str, text: str, forged: dict | None = None) -> Turn:
        client, headers = self.sign_in(who)
        asked, started = len(self.log.lines), time.perf_counter()
        try:
            answer = client.post("/ai-assistant/ask/", json={"message": text} | (forged or {}), headers=headers)
            status = answer.status_code
            body = answer.json() if status == 200 else {}
        except (httpx.HTTPError, ValueError):
            status, body = 0, {}
        seconds = time.perf_counter() - started
        self._wait_for_notes(asked)
        counted = count(self.log.lines[self.mark :])
        self.mark = len(self.log.lines)
        # No count in the log for a Claude answer: assume the most it can be, never zero.
        missing = body.get("route") != "rules" and not counted["calls"]
        self.budget.used += 5 if missing else counted["calls"]
        return Turn(
            status, str(body.get("reply", "")), str(body.get("route", "")), list(body.get("tools_used", [])),
            list(body.get("sources", [])), seconds, counted["tokens_in"], counted["tokens_out"], counted["found"],
        )  # fmt: skip

    def act(self, who: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict, float, str]:
        """An action step through the panel's own addresses: /ai-assistant/ask/ or /ai-assistant/actions/."""
        client, headers = self.sign_in(who)
        asked, started = len(self.log.lines), time.perf_counter()
        try:
            answer = client.request(method, path, json=body, headers=headers)
            status = answer.status_code
            data = answer.json()
        except (httpx.HTTPError, ValueError):
            status, data = 0, {}
        seconds = time.perf_counter() - started
        if path.endswith("/ask/"):
            self._wait_for_notes(asked)
        lines = self.log.lines[self.mark :]
        counted = count(lines)
        self.mark = len(self.log.lines)
        self.budget.used += counted["calls"]
        for line in lines:
            if self.model == "unknown" and (m := re.search(r"^claude .*\bmodel=(\S+)", line["message"])):
                self.model = m[1]
        data = data if isinstance(data, dict) else {}
        return status, data | {"_tokens": (counted["tokens_in"], counted["tokens_out"])}, seconds, str(data.get("route", ""))

    def _wait_for_notes(self, asked: int) -> None:
        """The assistant writes its chat notes after the answer: let that end before the next question."""
        end = time.monotonic() + 4
        while time.monotonic() < end:
            new = self.log.lines[asked:]
            for line in new:
                if m := re.search(r"^claude .*prompt=(\S+) model=(\S+)", line["message"]):
                    self.prompt, self.model = m.groups()
            if any(line["message"].startswith("notes ") for line in new):
                return
            time.sleep(0.1)


def sign_in(url: str, email: str, password: str) -> tuple[httpx.Client, dict]:
    client = httpx.Client(base_url=url, timeout=30)
    client.get("/login/").raise_for_status()
    answer = client.post(
        "/login/",
        data={"username": email, "password": password, "csrfmiddlewaretoken": client.cookies["csrftoken"]},
        headers={"Referer": f"{url}/login/"},
    )
    if answer.status_code != 302 or "sessionid" not in client.cookies:
        raise RuntimeError(f"sign-in failed for {email} (HTTP {answer.status_code})")
    page = client.get("/employee/employee-profile/", follow_redirects=True)
    token = re.search(r'data-csrf="([^"]+)"', page.text)
    return client, {
        "X-CSRFToken": token[1] if token else client.cookies.get("csrftoken", ""),
        "Referer": f"{url}/",
    }
