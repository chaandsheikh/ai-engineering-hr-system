"""Publishing through the real bridge, as the Policy documents page does it."""

import json
import time
from pathlib import Path

import httpx

from tests.integration.helpers import HORILLA, WebUser

DOCS = Path(__file__).parents[2] / "sample_docs"
API = "/ai-assistant/policies/api/"
HANDBOOK = {
    "doc_key": "NW-HR-POL-001",
    "title": "Employee HR Policy Handbook",
    "offices": ["London", "Berlin"],
}


class Publisher:
    def __init__(self, user: WebUser):
        self.user, self.c = user, user.c
        self.headers = {"X-CSRFToken": user.csrf, "Referer": f"{HORILLA}/"}

    def list(self) -> httpx.Response:
        return self.c.get(API)

    def upload(self, name: str, data: bytes | None = None) -> httpx.Response:
        content = data if data is not None else (DOCS / name).read_bytes()
        return self.c.post(API, files={"file": (name, content)}, headers=self.headers, timeout=60)

    def act(self, id_: str, action: str, details: dict | None = None) -> httpx.Response:
        return self.c.post(
            f"{API}{id_}/{action}/",
            content=json.dumps(details) if details else b"",
            headers=self.headers | {"Content-Type": "application/json"},
        )

    def delete(self, id_: str) -> httpx.Response:
        return self.c.delete(f"{API}{id_}/", headers=self.headers)

    def wait(self, id_: str, seconds: int = 60) -> dict:
        end = time.time() + seconds
        while time.time() < end:
            d = next(d for d in self.list().json()["documents"] if d["id"] == id_)
            if d["status"] != "processing" and not d["reindex"]:
                return d
            time.sleep(0.5)
        raise AssertionError("still processing")

    def details(self, version: str, start: str, **extra) -> dict:
        company = self.list().json()["company"]["id"]
        return {
            "version": version, "effective_from": start, "effective_to": None,
            "company_id": company, "contract_types": [], "audience": "all",
        } | HANDBOOK | extra  # fmt: skip

    def publish_file(self, name: str, version: str, start: str, **extra) -> str:
        """Upload, wait, publish; a document that is already published stays as it is."""
        r = self.upload(name)
        assert r.status_code == 200, r.text
        d = self.wait(r.json()["id"])
        if d["status"] in ("ready", "withdrawn"):
            r = self.act(d["id"], "publish", self.details(version, start, **extra))
            assert r.status_code == 200, r.text
        return d["id"]


def ensure_handbook(publisher: Publisher) -> str:
    return publisher.publish_file("Northwind_HR_Policy_Handbook_v3.0.pdf", "3.0", "2026-01-01")
