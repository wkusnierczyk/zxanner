"""Serves the web UI, which is built into this package (`ui/`, `make ui`)."""

from __future__ import annotations

from pathlib import Path
from typing import Final

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response

FOLDER: Final = Path(__file__).parent / "web"
#: The page runs its own scripts and shows its own images, and no other site can frame it.
POLICY: Final = (
    "default-src 'self'; img-src 'self' blob: data:; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)


def install(app: FastAPI, folder: Path = FOLDER) -> None:
    """Goes last: it answers whatever the API does not."""

    def page(request: Request) -> Response:
        path = request.path_params["path"]
        index = folder / "index.html"
        if not index.is_file():
            return PlainTextResponse(
                "The web page is not built: run `make ui`. The API is at /api/docs.", 404
            )
        found = (folder / path).resolve()
        if path and found.is_relative_to(folder.resolve()) and found.is_file():
            # Names under assets/ carry a hash of their content.
            lasting = path.startswith("assets/")
            caching = "public, max-age=31536000, immutable" if lasting else "no-cache"
            return FileResponse(found, headers={"Cache-Control": caching})
        if path:
            return PlainTextResponse("Not found", 404)
        headers = {"Content-Security-Policy": POLICY, "Cache-Control": "no-cache"}
        return FileResponse(index, headers=headers)

    app.add_route("/{path:path}", page, include_in_schema=False)
