#  Copyright 2026 Canonical Ltd.  This software is licensed under the
#  GNU Affero General Public License version 3 (see the file LICENSE).

from datetime import datetime

from fastapi import Depends
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from maasapiserver.common.api.base import Handler, handler
from maasapiserver.v3.api import services
from maasapiserver.v3.auth.base import (
    check_authentication,
    get_authenticated_user,
)
from maascommon.fips import get_fips_status
from maascommon.hardening import is_hardening_enabled
from maasservicelayer.models.auth import AuthenticatedUser
from maasservicelayer.models.configurations import (
    MAASUrlConfig,
    VaultEnabledConfig,
)
from maasservicelayer.models.secrets import TLSSecret
from maasservicelayer.services import ServiceCollectionV3
from provisioningserver.certificates import Certificate
from provisioningserver.utils.version import get_running_version


class TLSCertificateResponse(BaseModel):
    cn: str
    certificate: str
    expiration: datetime | None = None
    fingerprint: str


class SystemInfoResponse(BaseModel):
    fips_active: bool
    hardening_active: bool
    version: str
    maas_url: str
    vault_enabled: bool
    tls_certificate: TLSCertificateResponse | None = None


async def get_tls_certificate(
    services: ServiceCollectionV3,
) -> TLSCertificateResponse | None:
    secret = await services.secrets.get_composite_secret(
        TLSSecret(), default=None
    )
    if not secret or not secret.get("key") or not secret.get("cert"):
        return None
    cert = Certificate.from_pem(
        secret["key"],
        secret["cert"],
        ca_certs_material=secret.get("cacert", ""),
    )
    return TLSCertificateResponse(
        cn=cert.cn(),
        certificate=cert.certificate_pem(),
        expiration=cert.expiration(),
        fingerprint=cert.cert_hash(),
    )


class SystemHandler(Handler):
    """System information API handler."""

    TAGS = ["System"]

    @handler(
        path="/system/info",
        methods=["GET"],
        tags=TAGS,
        responses={200: {"model": SystemInfoResponse}},
        dependencies=[Depends(check_authentication())],
    )
    async def get_system_info(
        self,
        services: ServiceCollectionV3 = Depends(services),  # noqa: B008
        authenticated_user: AuthenticatedUser | None = Depends(  # noqa: B008
            get_authenticated_user
        ),
    ) -> SystemInfoResponse:
        assert authenticated_user is not None
        fips_status = get_fips_status()
        version = await run_in_threadpool(get_running_version)
        hardening_enabled = is_hardening_enabled()
        configs = await services.configurations.get_many(
            {MAASUrlConfig.name, VaultEnabledConfig.name}
        )
        # Both configs are nullable, so a stored null would override the
        # default and break the non-nullable response fields.
        maas_url = configs[MAASUrlConfig.name] or MAASUrlConfig.default
        assert maas_url is not None
        vault_enabled = bool(configs[VaultEnabledConfig.name])

        return SystemInfoResponse(
            fips_active=fips_status.enabled,
            hardening_active=hardening_enabled,
            version=version.short_version,
            maas_url=maas_url,
            vault_enabled=vault_enabled,
            tls_certificate=await get_tls_certificate(services),
        )
