# Copyright 2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).

from fastapi import Depends

from maasapiserver.common.api.base import Handler, handler
from maasapiserver.v3.api import services
from maasapiserver.v3.api.public.models.responses.architectures import (
    ArchitecturesListResponse,
)
from maasapiserver.v3.auth.base import check_authentication
from maasservicelayer.services import ServiceCollectionV3


class ArchitecturesHandler(Handler):
    """Architectures API handler."""

    TAGS = ["Architectures"]

    @handler(
        path="/architectures",
        methods=["GET"],
        tags=TAGS,
        responses={200: {"model": ArchitecturesListResponse}},
        status_code=200,
        dependencies=[Depends(check_authentication())],
    )
    async def list_architectures(
        self,
        services: ServiceCollectionV3 = Depends(services),  # noqa: B008
    ) -> ArchitecturesListResponse:
        """List the usable architectures.

        An architecture is usable when it has at least one commissioning
        image and at least one install image.
        """
        return ArchitecturesListResponse(
            items=await services.boot_resources.get_usable_architectures()
        )
