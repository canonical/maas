# Copyright 2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from maascommon.enums.interface import (
    BondLacpRate,
    BondMode,
    BondXmitHashPolicy,
)


class BondOptions(BaseModel):
    """Bond option values and labels."""

    model_config = ConfigDict(extra="forbid")

    modes: list[Annotated[list[BondMode], Field(min_length=2, max_length=2)]]
    lacp_rates: list[
        Annotated[list[BondLacpRate], Field(min_length=2, max_length=2)]
    ]
    xmit_hash_policies: list[
        Annotated[list[BondXmitHashPolicy], Field(min_length=2, max_length=2)]
    ]
