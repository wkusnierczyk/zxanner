from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from service_bench import Service
from zxanner_service import web


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    folder = tmp_path / "web"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text("<title>zxanner</title>")
    (folder / "assets" / "app-123.js").write_text("run()")
    (tmp_path / "secret.txt").write_text("secret")
    return folder


async def get(folder: Path, path: str) -> httpx.Response:
    app = FastAPI()
    web.install(app, folder)
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
        return await http.get(path)


async def test_the_page_and_its_assets(folder: Path) -> None:
    index = await get(folder, "/")
    assert "zxanner" in index.text
    assert "default-src 'self'" in index.headers["content-security-policy"]
    script = await get(folder, "/assets/app-123.js")
    assert "immutable" in script.headers["cache-control"]
    assert "javascript" in script.headers["content-type"]
    assert (await get(folder, "/assets/gone.js")).status_code == 404


@pytest.mark.parametrize(
    "path", ["/%2e%2e/secret.txt", "/assets/..%2F..%2Fsecret.txt", "/%2Fetc/hosts"]
)
async def test_nothing_outside_the_folder_is_served(folder: Path, path: str) -> None:
    answer = await get(folder, path)
    assert answer.status_code == 404
    assert "secret" not in answer.text


async def test_without_a_built_page_the_service_says_what_to_do(tmp_path: Path) -> None:
    answer = await get(tmp_path, "/")
    assert (answer.status_code, "make ui" in answer.text) == (404, True)


def test_the_api_keeps_its_own_way_of_saying_no(service: Service) -> None:
    answer = httpx.get(f"{service.url}/api/no/such/thing")
    assert (answer.status_code, answer.json()["kind"]) == (404, "not_found")
