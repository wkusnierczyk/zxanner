"""Runs `scanimage`, and turns how it ends into the shared typed errors."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from zxanner_device.errors import ErrorCode, ScannerError

COMMAND_ENV: Final = "ZXANNER_SCANIMAGE"

#: `scanimage` exits with SANE's own status.
EXITS: Final = {
    2: ErrorCode.CANCELLED,
    3: ErrorCode.BUSY,
    6: ErrorCode.JAM,
    7: ErrorCode.FEEDER_EMPTY,
    8: ErrorCode.COVER_OPEN,
    9: ErrorCode.DEVICE_ERROR,
    11: ErrorCode.UNREACHABLE,
}
#: Versions and drivers differ in the exit code, so what they say counts first.
SAYINGS: Final = (
    ("out of documents", ErrorCode.FEEDER_EMPTY),
    ("no documents", ErrorCode.FEEDER_EMPTY),
    ("feeder jammed", ErrorCode.JAM),
    ("cover is open", ErrorCode.COVER_OPEN),
    ("device busy", ErrorCode.BUSY),
    ("operation was cancelled", ErrorCode.CANCELLED),
    ("access to resource has been denied", ErrorCode.UNREACHABLE),
    ("open of device", ErrorCode.UNREACHABLE),
    ("no sane devices found", ErrorCode.UNREACHABLE),
    ("error during device i/o", ErrorCode.DEVICE_ERROR),
)


@dataclass(frozen=True)
class Finished:
    arguments: tuple[str, ...]
    status: int
    output: str
    complaint: str
    seconds: float


type Witness = Callable[[Finished], None]


def scanimage() -> tuple[str, ...]:
    return (os.environ.get(COMMAND_ENV) or "scanimage",)


def error_of(finished: Finished) -> ScannerError:
    complaint = finished.complaint.strip()
    said = complaint.lower()
    code = next((code for words, code in SAYINGS if words in said), None)
    code = code or EXITS.get(finished.status, ErrorCode.PROTOCOL_ERROR)
    last = complaint.splitlines()[-1] if complaint else f"scanimage ended with {finished.status}"
    detail: dict[str, Any] = {"exit_status": finished.status, "said": complaint[-500:]}
    return ScannerError(code, last.removeprefix("scanimage: "), backend_detail=detail)


async def spawn(command: Sequence[str], arguments: Sequence[str]) -> asyncio.subprocess.Process:
    # Its words are read, so they must be the untranslated ones.
    environment = os.environ | {"LC_ALL": "C"}
    try:
        return await asyncio.create_subprocess_exec(
            *command,
            *arguments,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=environment,
        )
    except (FileNotFoundError, PermissionError) as error:
        detail = f"{command[0]} cannot be run; install SANE's command line tools (sane-utils)"
        raise ScannerError(ErrorCode.BACKEND_MISSING, detail) from error


async def run(
    command: Sequence[str], arguments: Sequence[str], timeout: float, witness: Witness | None = None
) -> str:
    """Runs it to the end and returns what it printed."""
    started = time.monotonic()
    process = await spawn(command, arguments)
    assert process.stdout
    assert process.stderr
    output, complaint = bytearray(), bytearray()
    pouring = [
        asyncio.create_task(pour(process.stdout, output)),
        asyncio.create_task(pour(process.stderr, complaint)),
    ]
    try:
        async with asyncio.timeout(timeout):
            await gone(process)
            await settle(pouring)
    except TimeoutError:
        raise ScannerError(ErrorCode.TIMEOUT, f"scanimage took over {timeout:g} seconds") from None
    finally:
        await settle(pouring, patience=0)
        await stop(process)
    finished = Finished(
        tuple(arguments),
        process.returncode or 0,
        output.decode(errors="replace"),
        complaint.decode(errors="replace"),
        time.monotonic() - started,
    )
    if witness:
        witness(finished)
    if finished.status:
        raise error_of(finished)
    return finished.output


# Drivers may read the device in a helper process of their own, which inherits the output. It can outlive
# `scanimage` and keep the output open, so the end is when `scanimage` is gone, not when the output closes.


async def gone(process: asyncio.subprocess.Process) -> None:
    """Waits for the process itself. Its own `wait` also waits for everyone who has its output."""
    while process.returncode is None:
        await asyncio.sleep(0.02)


async def pour(stream: asyncio.StreamReader, into: bytearray) -> None:
    while data := await stream.read(65536):
        into += data


async def settle(tasks: Sequence[asyncio.Task[None]], patience: float = 0.5) -> None:
    """Lets readers take what is still on its way, and then stops them."""
    if tasks and patience:
        await asyncio.wait(tasks, timeout=patience)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def stop(process: asyncio.subprocess.Process) -> None:
    """Interrupts it, which makes it tell the device to stop, and insists if it does not listen."""
    for how, patience in ((signal.SIGINT, 10.0), (signal.SIGTERM, 3.0), (signal.SIGKILL, 3.0)):
        if process.returncode is not None:
            break
        with contextlib.suppress(ProcessLookupError):
            process.send_signal(how)
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(patience):
                await gone(process)
    # Closes this side of its output, which a helper may still hold on the other. There is no public way.
    transport = getattr(process, "_transport", None)
    if transport is not None:
        transport.close()
