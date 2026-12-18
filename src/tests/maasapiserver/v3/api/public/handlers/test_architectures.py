#  Copyright 2026 Canonical Ltd.  This software is licensed under the
#  GNU Affero General Public License version 3 (see the file LICENSE).

from unittest.mock import Mock

from httpx import AsyncClient
import pytest

from maasapiserver.v3.constants import V3_API_PREFIX
from tests.maasapiserver.v3.api.public.handlers.base import (
    ApiCommonTests,
    Endpoint,
)


class TestArchitecturesApi(ApiCommonTests):
    BASE_PATH = f"{V3_API_PREFIX}/architectures"

    @pytest.fixture
    def endpoints_with_authorization(self) -> list[Endpoint]:
        return []

    @pytest.fixture
    def endpoints_with_authentication_only(self) -> list[Endpoint]:
        return [Endpoint(method="GET", path=self.BASE_PATH)]

    async def test_list_architectures(
        self,
        services_mock: Mock,
        mocked_api_client_user: AsyncClient,
    ) -> None:
        services_mock.boot_resources.get_usable_architectures.return_value = [
            "amd64/generic",
            "arm64/generic",
        ]

        response = await mocked_api_client_user.get(self.BASE_PATH)

        assert response.status_code == 200
        assert response.json() == {"items": ["amd64/generic", "arm64/generic"]}
        services_mock.boot_resources.get_usable_architectures.assert_called_once_with()

    async def test_list_architectures_empty(
        self,
        services_mock: Mock,
        mocked_api_client_user: AsyncClient,
    ) -> None:
        services_mock.boot_resources.get_usable_architectures.return_value = []

        response = await mocked_api_client_user.get(self.BASE_PATH)

        assert response.status_code == 200
        assert response.json() == {"items": []}

    async def test_list_architectures_not_authenticated(
        self, mocked_api_client: AsyncClient
    ) -> None:
        response = await mocked_api_client.get(self.BASE_PATH)
        assert response.status_code == 401
