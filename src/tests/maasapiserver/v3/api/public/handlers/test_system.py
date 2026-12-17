#  Copyright 2026 Canonical Ltd.  This software is licensed under the
#  GNU Affero General Public License version 3 (see the file LICENSE).
from datetime import datetime
from unittest.mock import Mock, patch

from httpx import AsyncClient
import pytest

from maasapiserver.v3.constants import V3_API_PREFIX
from maasservicelayer.models.configurations import (
    MAASUrlConfig,
    VaultEnabledConfig,
)
from maasservicelayer.models.secrets import TLSSecret
from provisioningserver.testing.certificates import get_sample_cert
from tests.maasapiserver.v3.api.public.handlers.base import (
    ApiCommonTests,
    Endpoint,
)


@pytest.fixture
def system_status_mocks():
    with (
        patch(
            "maasapiserver.v3.api.public.handlers.system.get_fips_status",
            return_value=Mock(enabled=True),
        ),
        patch(
            "maasapiserver.v3.api.public.handlers.system.get_running_version",
            return_value=Mock(short_version="3.7.2"),
        ),
        patch(
            "maasapiserver.v3.api.public.handlers.system.is_hardening_enabled",
            return_value=True,
        ),
    ):
        yield


@pytest.mark.usefixtures("system_status_mocks")
class TestSystemApi(ApiCommonTests):
    BASE_PATH = f"{V3_API_PREFIX}/system/info"

    @pytest.fixture
    def endpoints_with_authorization(self) -> list[Endpoint]:
        return []

    @pytest.fixture
    def endpoints_with_authentication_only(self) -> list[Endpoint]:
        """The subclass should return a list of endpoints that need authentication only."""
        return [Endpoint(method="GET", path=self.BASE_PATH)]

    async def test_get_system_info_user(
        self,
        services_mock: Mock,
        mocked_api_client_user: AsyncClient,
    ) -> None:
        services_mock.configurations.get_many.return_value = {
            MAASUrlConfig.name: "http://maas.example.com:5240/MAAS",
            VaultEnabledConfig.name: True,
        }
        services_mock.secrets.get_composite_secret.return_value = None

        response = await mocked_api_client_user.get(self.BASE_PATH)

        assert response.status_code == 200
        assert response.json() == {
            "fips_active": True,
            "hardening_active": True,
            "version": "3.7.2",
            "maas_url": "http://maas.example.com:5240/MAAS",
            "vault_enabled": True,
            "tls_certificate": None,
        }
        services_mock.configurations.get_many.assert_called_once_with(
            {MAASUrlConfig.name, VaultEnabledConfig.name}
        )
        services_mock.secrets.get_composite_secret.assert_called_once_with(
            TLSSecret(), default=None
        )

    async def test_get_system_info_with_tls_certificate(
        self,
        services_mock: Mock,
        mocked_api_client_user: AsyncClient,
    ) -> None:
        cert = get_sample_cert(name="maas.example.com", key_bits=2048)
        services_mock.configurations.get_many.return_value = {
            MAASUrlConfig.name: MAASUrlConfig.default,
            VaultEnabledConfig.name: False,
        }
        services_mock.secrets.get_composite_secret.return_value = {
            "key": cert.private_key_pem(),
            "cert": cert.certificate_pem(),
        }

        response = await mocked_api_client_user.get(self.BASE_PATH)

        assert response.status_code == 200
        tls_certificate = response.json()["tls_certificate"]
        assert tls_certificate["cn"] == "maas.example.com"
        assert tls_certificate["certificate"] == cert.certificate_pem()
        assert tls_certificate["fingerprint"] == cert.cert_hash()
        assert (
            datetime.fromisoformat(tls_certificate["expiration"])
            == cert.expiration()
        )
        assert cert.private_key_pem() not in response.text

    async def test_get_system_info_null_configs_use_defaults(
        self,
        services_mock: Mock,
        mocked_api_client_user: AsyncClient,
    ) -> None:
        services_mock.configurations.get_many.return_value = {
            MAASUrlConfig.name: None,
            VaultEnabledConfig.name: None,
        }
        services_mock.secrets.get_composite_secret.return_value = None

        response = await mocked_api_client_user.get(self.BASE_PATH)

        assert response.status_code == 200
        assert response.json()["maas_url"] == MAASUrlConfig.default
        assert response.json()["vault_enabled"] is VaultEnabledConfig.default

    async def test_get_system_info_not_authenticated(
        self, mocked_api_client: AsyncClient
    ) -> None:
        response = await mocked_api_client.get(self.BASE_PATH)
        assert response.status_code == 401
