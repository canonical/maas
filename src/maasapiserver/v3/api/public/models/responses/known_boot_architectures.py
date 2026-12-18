# Copyright 2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, WithJsonSchema


class KnownBootArchitecture(BaseModel):
    """A network boot method and its architecture metadata."""

    model_config = ConfigDict(extra="forbid")

    name: str
    bios_boot_method: str
    bootloader_arches: str
    arch_octet: Annotated[
        str | list[str] | None,
        WithJsonSchema(
            {
                "anyOf": [
                    {"type": "string", "nullable": True},
                    {"type": "array", "items": {"type": "string"}},
                ]
            }
        ),
    ]
    protocol: Literal["http", "tftp"]
