"""Where things are. Read from `config.yaml` in the data directory; every setting has a default."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

import yaml
from pydantic import Field, ValidationError, field_validator
from zxanner_device.capabilities import Model

DATA_ENV: Final = "ZXANNER_DATA"


class ConfigError(Exception):
    pass


class Config(Model):
    #: Addresses of scanners to use beside those found on the network.
    devices: tuple[str, ...] = ()
    #: Folders exports can go to, by name. The first is the default.
    destinations: dict[str, Path] = Field(default_factory=dict)
    discovery_seconds: float = Field(default=3, gt=0, le=60)
    #: Where the service listens. Only this machine, unless told otherwise: it asks for no password.
    host: str = "127.0.0.1"
    port: int = Field(default=8420, ge=0, le=65535)
    #: Names the service is reached by, beside addresses, localhost and `.local` names.
    allowed_hosts: tuple[str, ...] = ()
    #: How long a job goes on without the client that owns it, so that a page can be reloaded.
    owner_grace_seconds: float = Field(default=5, ge=0, le=600)

    @field_validator("destinations")
    @classmethod
    def _absolute(cls, value: dict[str, Path]) -> dict[str, Path]:
        expanded = {name: path.expanduser() for name, path in value.items()}
        for name, path in expanded.items():
            if not path.is_absolute():
                raise ValueError(f"the destination {name!r} needs a full path, not {path}")
        return expanded


def data_folder() -> Path:
    if configured := os.environ.get(DATA_ENV):
        return Path(configured).expanduser()
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "zxanner"


def load_config(data: Path) -> Config:
    path = data / "config.yaml"
    if not path.is_file():
        return Config(destinations={"exports": data / "exports"})
    try:
        config = Config.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except (yaml.YAMLError, ValidationError) as error:
        raise ConfigError(f"{path}: {error}") from error
    if not config.destinations:
        config = config.model_copy(update={"destinations": {"exports": data / "exports"}})
    return config
