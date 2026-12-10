"""Everything put together: what the service and the command line both stand on."""

from __future__ import annotations

from pathlib import Path
from typing import Self

from zxanner_device.backend import DeviceDescriptor
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.manager import DeviceManager

from zxanner_core.config import Config, data_folder, load_config
from zxanner_core.export import Export, Exporter, OutputSettings, write_export
from zxanner_core.preset import PresetBook, Resolved, Unresolvable, resolve
from zxanner_core.recipe import RecipeBook
from zxanner_core.runner import Listener, Runner
from zxanner_core.storage import Storage, StorageError


class UnknownDestination(StorageError):
    def __init__(self, name: str, known: list[str]) -> None:
        message = f"no destination {name!r}; there is {', '.join(known)}"
        super().__init__("destination_not_found", message)


class Application:
    """Use it as an async context manager."""

    def __init__(
        self,
        data: Path | None = None,
        *,
        manager: DeviceManager | None = None,
        listener: Listener | None = None,
    ) -> None:
        folder = (data or data_folder()).expanduser().resolve()
        self.config: Config = load_config(folder)
        self.storage = Storage(folder)
        self.manager = manager or DeviceManager.installed()
        self.recipes = RecipeBook(folder / "recipes")
        self.presets = PresetBook(folder / "presets")
        self.exporter = Exporter(self.storage, self.recipes)
        self.renderer = self.exporter.renderer
        self.runner = Runner(self.manager, self.storage, listener)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.manager.close()
        self.storage.close()

    async def discover(self, timeout: float | None = None) -> list[DeviceDescriptor]:
        """Looks on the network, and at the configured addresses that are not known yet."""
        await self.manager.discover(timeout or self.config.discovery_seconds)
        known = {device.address for device in self.manager.devices.values()}
        for address in self.config.devices:
            if any(address in other for other in known):
                continue
            try:
                await self.manager.connect(address)
            except ScannerError as error:
                self.manager.problems[address] = error
            else:
                self.manager.problems.pop(address, None)
        return list(self.manager.devices.values())

    async def ensure(self, id: str) -> DeviceDescriptor:
        """A device by its id, reached again if it is known from before but not connected."""
        if id in self.manager.devices:
            return self.manager.devices[id]
        for device in self.storage.devices():
            if device.id == id:
                found = await self.manager.connect(device.address, device.backend)
                if found.id == id:
                    return found
                message = f"another device answers at {device.address}; discover devices again"
                raise ScannerError(ErrorCode.UNREACHABLE, message)
        raise ScannerError(ErrorCode.DEVICE_UNKNOWN, f"no device {id!r} is known")

    async def resolve_preset(self, name: str, device: DeviceDescriptor) -> Resolved | Unresolvable:
        capabilities = await self.manager.capabilities(device.id)
        return resolve(self.presets.get(name), capabilities, device)

    def export(
        self, document: str, settings: OutputSettings, folder: Path
    ) -> tuple[Export, list[Path]]:
        """Makes the files and writes them. Slow: call it from a thread when anything else waits."""
        result = self.exporter.export(self.storage.document(document), settings)
        return result, write_export(result, folder)

    def destination(self, name: str = "") -> Path:
        found = self.config.destinations
        if not name:
            return next(iter(found.values()))
        if name not in found:
            raise UnknownDestination(name, list(found))
        return found[name]
