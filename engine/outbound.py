"""Outbound threads: deliver FHIR resources to their destinations.

Two kinds, chosen by `type` in routes.yaml:
  file  writes each resource to <directory>/<resourceType>/<id>.json
  rest  sends each resource to a FHIR server with HTTP PUT <base_url>/<type>/<id>

PUT (not POST) because our resources already have stable IDs: sending the
same patient twice updates one record instead of creating a duplicate. In
FHIR terms this is an "update", and it makes resends safe to repeat.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import httpx

log = logging.getLogger(__name__)


class DeliveryError(Exception):
    """A destination refused the data or could not be reached.

    `permanent` marks errors that retrying cannot fix: the server understood
    the request and said no (HTTP 4xx, e.g. invalid FHIR). Connection
    failures and server errors (5xx) are temporary and worth retrying.
    """

    def __init__(self, message: str, permanent: bool = False) -> None:
        super().__init__(message)
        self.permanent = permanent


def _server_explanation(resp: httpx.Response) -> str:
    """FHIR servers explain errors in an OperationOutcome; pull out its text."""
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:200]
    issues = body.get("issue", []) if isinstance(body, dict) else []
    texts = [i.get("diagnostics") or i.get("details", {}).get("text", "") for i in issues]
    return "; ".join(t for t in texts if t)[:300]


class FileDestination:
    def __init__(self, name: str, directory: str | Path) -> None:
        self.name = name
        self.directory = Path(directory)

    def send(self, resources: list[dict]) -> None:
        try:
            for res in resources:
                folder = self.directory / res["resourceType"]
                folder.mkdir(parents=True, exist_ok=True)
                (folder / f"{res['id']}.json").write_text(
                    json.dumps(res, indent=2), encoding="utf-8")
        except OSError as exc:
            raise DeliveryError(f"File write failed: {exc}") from exc


class RestDestination:
    def __init__(self, name: str, base_url: str, timeout: float = 5.0,
                 client: httpx.Client | None = None) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=timeout)

    def send(self, resources: list[dict]) -> None:
        for res in resources:
            url = f"{self.base_url}/{res['resourceType']}/{res['id']}"
            try:
                resp = self.client.put(url, json=res,
                                       headers={"Content-Type": "application/fhir+json"})
            except httpx.HTTPError as exc:
                raise DeliveryError(f"Cannot reach {url}: {exc.__class__.__name__}") from exc
            if resp.status_code >= 300:
                detail = _server_explanation(resp)
                raise DeliveryError(
                    f"{url} returned HTTP {resp.status_code}" + (f": {detail}" if detail else ""),
                    permanent=400 <= resp.status_code < 500)


def build_destinations(outbound_config: dict) -> dict:
    """Create destination objects from the `outbound:` section of routes.yaml."""
    destinations = {}
    for name, cfg in outbound_config.items():
        if cfg["type"] == "file":
            destinations[name] = FileDestination(name, cfg["directory"])
        elif cfg["type"] == "rest":
            destinations[name] = RestDestination(name, cfg["base_url"])
        else:
            raise ValueError(f"Outbound {name}: unknown type {cfg['type']!r}")
    return destinations


def send_with_retries(dest, resources: list[dict], delays: list[float]) -> tuple[bool, int, str]:
    """Try once, then retry after each delay. Returns (ok, attempts, last_error)."""
    attempts, error = 0, ""
    for wait in [0.0, *delays]:
        if wait:
            time.sleep(wait)
        attempts += 1
        try:
            dest.send(resources)
            return True, attempts, ""
        except DeliveryError as exc:
            error = str(exc)
            log.warning("%s: attempt %d failed: %s", dest.name, attempts, error)
            if exc.permanent:          # the server rejected the data: retrying won't help
                break
    return False, attempts, error
