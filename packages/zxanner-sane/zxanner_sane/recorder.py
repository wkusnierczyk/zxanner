"""Records what `scanimage` says, for the probe tool."""

from __future__ import annotations

from typing import Any

from zxanner_device.quirks import QuirkBook
from zxanner_device.validate import ValidatedRequest

from zxanner_sane.backend import SaneBackend
from zxanner_sane.command import Finished
from zxanner_sane.mapping import source_names
from zxanner_sane.options import parse_options


class SaneRecorder:
    protocol = "sane"

    def __init__(self) -> None:
        self._exchanges: list[dict[str, Any]] = []
        self._documents: dict[str, bytes] = {}

    def backend(self, quirks: QuirkBook) -> SaneBackend:
        return SaneBackend(quirks, witness=self._see)

    def documents(self) -> dict[str, bytes]:
        return dict(self._documents)

    def take(self) -> list[dict[str, Any]]:
        taken, self._exchanges = self._exchanges, []
        return taken

    def settings(self, request: ValidatedRequest) -> dict[str, Any]:
        asked = request.request
        return {
            "source": asked.source,
            "color": asked.color.value,
            "bits": asked.bits,
            "format": asked.format,
            "resolution": [asked.resolution.x, asked.resolution.y],
            "regions": [[r.x, r.y, r.width, r.height] for r in asked.regions],
        }

    async def close(self) -> None:
        pass

    def _see(self, finished: Finished) -> None:
        arguments = list(finished.arguments)
        kept = {
            "command": arguments,
            "status": finished.status,
            "seconds": round(finished.seconds, 3),
            "said": finished.complaint,
        }
        if "-f" in arguments:
            self._documents["list.txt"] = finished.output.encode()
        elif "-A" in arguments and finished.status == 0:
            self._documents[self._file(arguments, finished.output)] = finished.output.encode()
        self._exchanges.append(kept)

    def _file(self, arguments: list[str], output: str) -> str:
        theirs = next((a.partition("=")[2] for a in arguments if a.startswith("--source=")), None)
        names = source_names(parse_options(output))
        neutral = next((name for name, own in names.items() if own == theirs), None)
        return f"options-{neutral}.txt" if theirs and neutral else "options.txt"
