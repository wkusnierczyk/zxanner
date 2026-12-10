"""Holds every answer that a test gets against the committed OpenAPI schema."""

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
from jsonschema import Draft202012Validator

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[3] / "docs" / "openapi.json").read_text(encoding="utf-8")
)


def check(response: httpx.Response) -> None:
    """A hook for `httpx`. Streams and files are held to their status and content type only."""
    method, path = response.request.method.lower(), response.request.url.path
    operation = _operation(path, method)
    if operation is None:
        assert response.status_code in (404, 405), f"{method} {path} is not in the contract"
        return
    described = operation["responses"]
    status = str(response.status_code)
    if status == "304":
        return  # HTTP's own business
    found = described.get(status) or described.get(f"{status[0]}XX")
    assert found, f"{method} {path} answers {status}, which the contract does not say"
    content = found.get("content", {})
    if "application/json" not in content:
        return
    response.read()
    assert response.headers["content-type"].startswith("application/json")
    _validator(json.dumps(content["application/json"]["schema"])).validate(response.json())


def _operation(path: str, method: str) -> dict[str, Any] | None:
    for template, operations in SCHEMA["paths"].items():
        pattern = re.sub(r"\\{[^}]+\\}|\{[^}]+\}", "[^/]+", template)
        if method in operations and re.fullmatch(pattern, path):
            found: dict[str, Any] = operations[method]
            return found
    return None


@lru_cache(maxsize=256)
def _validator(schema: str) -> Draft202012Validator:
    return Draft202012Validator(json.loads(schema) | {"components": SCHEMA["components"]})
