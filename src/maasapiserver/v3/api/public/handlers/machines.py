# Copyright 2024-2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).

from typing import Annotated

from fastapi import Depends

from maasapiserver.common.api.base import Handler, handler
from maasapiserver.common.api.models.responses.errors import (
    ConflictBodyResponse,
    ForbiddenBodyResponse,
    NotFoundBodyResponse,
    UnauthorizedBodyResponse,
    ValidationErrorBodyResponse,
)
from maasapiserver.v3.api import services
from maasapiserver.v3.api.public.models.requests.machines import (
    MachineCommissionRequest,
)
from maasapiserver.v3.api.public.models.requests.query import PaginationParams
from maasapiserver.v3.api.public.models.responses.machines import (
    MachineResponse,
    MachinesListResponse,
    PciDeviceResponse,
    PciDevicesListResponse,
    PowerDriverResponse,
    UsbDeviceResponse,
    UsbDevicesListResponse,
)
from maasapiserver.v3.api.public.models.responses.operations import (
    OperationResponse,
)
from maasapiserver.v3.auth.base import (
    check_authentication,
    check_permissions,
    get_authenticated_user,
)
from maasapiserver.v3.constants import V3_API_PREFIX
from maascommon.enums.node import NodeStatus
from maascommon.enums.operations import OperationResourceType, OperationType
from maascommon.openfga.base import MAASResourceEntitlement
from maasservicelayer.db.filters import QuerySpec
from maasservicelayer.db.repositories.machines import MachineClauseFactory
from maasservicelayer.db.repositories.nodes import NodeClauseFactory
from maasservicelayer.exceptions.catalog import (
    BaseExceptionDetail,
    ConflictException,
    ForbiddenException,
    NotFoundException,
)
from maasservicelayer.exceptions.constants import (
    BOOT_RESOURCE_UNAVAILABLE_VIOLATION_TYPE,
    INVALID_MACHINE_STATUS_VIOLATION_TYPE,
    MACHINE_LOCKED_VIOLATION_TYPE,
    MISSING_ARCHITECTURE_VIOLATION_TYPE,
    MISSING_PERMISSIONS_VIOLATION_TYPE,
    OPERATION_IN_PROGRESS_VIOLATION_TYPE,
    UNEXISTING_RESOURCE_VIOLATION_TYPE,
    UNKNOWN_POWER_TYPE_VIOLATION_TYPE,
)
from maasservicelayer.models.auth import AuthenticatedUser
from maasservicelayer.services import ServiceCollectionV3

COMMISSIONABLE_STATUSES = frozenset(
    {
        NodeStatus.NEW,
        NodeStatus.READY,
        NodeStatus.FAILED_COMMISSIONING,
        NodeStatus.BROKEN,
    }
)


class MachinesHandler(Handler):
    """Machines API handler."""

    TAGS = ["Machines"]

    @handler(
        path="/machines",
        methods=["GET"],
        tags=TAGS,
        responses={
            200: {
                "model": MachinesListResponse,
            },
        },
        response_model_exclude_none=True,
        status_code=200,
        dependencies=[
            Depends(
                check_permissions(
                    openfga_permission=None,  # Permissions are handled in the handler.
                )
            )
        ],
    )
    async def list_machines(
        self,
        pagination_params: PaginationParams = Depends(),  # noqa: B008
        services: ServiceCollectionV3 = Depends(services),  # noqa: B008
        authenticated_user: AuthenticatedUser = Depends(  # noqa: B008
            get_authenticated_user
        ),
    ) -> MachinesListResponse:
        # The user can view all the machines in the visible pools and all the machines owned by them or unassigned in the view_available pools. For the way the OpenFGA model is designed, list_pools_with_view_available_machines_access will return all the pools with edit/deploy/view-all/view access.
        fga_client = services.openfga_tuples.get_client()
        view_access_pools = (
            await fga_client.list_pools_with_view_machines_access(
                authenticated_user.id
            )
        )
        available_access_pools = (
            await fga_client.list_pools_with_view_available_machines_access(
                authenticated_user.id
            )
        )
        where_clause = MachineClauseFactory.or_clauses(
            [
                MachineClauseFactory.with_resource_pool_ids(
                    set(view_access_pools)
                ),
                MachineClauseFactory.and_clauses(
                    [
                        MachineClauseFactory.or_clauses(
                            [
                                MachineClauseFactory.with_owner(None),
                                MachineClauseFactory.with_owner(
                                    authenticated_user.username
                                ),
                            ]
                        ),
                        MachineClauseFactory.with_resource_pool_ids(
                            set(available_access_pools)
                        ),
                    ]
                ),
            ]
        )

        query = QuerySpec(where=where_clause)

        machines = await services.machines.list(
            page=pagination_params.page,
            size=pagination_params.size,
            query=query,
        )
        return MachinesListResponse(
            items=[
                MachineResponse.from_model(
                    machine=machine,  # pyright: ignore [reportArgumentType]
                    self_base_hyperlink=f"{V3_API_PREFIX}/machines",
                )
                for machine in machines.items
            ],
            total=machines.total,
            next=(
                f"{V3_API_PREFIX}/machines?"
                f"{pagination_params.to_next_href_format()}"
                if machines.has_next(
                    pagination_params.page, pagination_params.size
                )
                else None
            ),
        )

    @handler(
        path="/machines/{system_id}/usb_devices",
        methods=["GET"],
        tags=TAGS,
        responses={
            200: {
                "model": UsbDevicesListResponse,
            },
        },
        response_model_exclude_none=True,
        status_code=200,
        dependencies=[
            Depends(
                check_permissions(
                    openfga_permission=MAASResourceEntitlement.CAN_VIEW_MACHINES
                )
            )
        ],
    )
    async def list_machine_usb_devices(
        self,
        system_id: str,
        pagination_params: PaginationParams = Depends(),  # noqa: B008
        services: ServiceCollectionV3 = Depends(services),  # noqa: B008
    ) -> UsbDevicesListResponse:
        usb_devices = await services.machines.list_machine_usb_devices(
            system_id=system_id,
            page=pagination_params.page,
            size=pagination_params.size,
        )
        return UsbDevicesListResponse(
            items=[
                UsbDeviceResponse.from_model(
                    usb_device=device,
                    self_base_hyperlink=f"{V3_API_PREFIX}/machines/{system_id}/usb_devices",
                )
                for device in usb_devices.items
            ],
            total=usb_devices.total,
            next=(
                f"{V3_API_PREFIX}/machines/{system_id}/usb_devices?"
                f"{pagination_params.to_next_href_format()}"
                if usb_devices.has_next(
                    pagination_params.page, pagination_params.size
                )
                else None
            ),
        )

    @handler(
        path="/machines/{system_id}/pci_devices",
        methods=["GET"],
        tags=TAGS,
        responses={
            200: {
                "model": PciDevicesListResponse,
            },
        },
        response_model_exclude_none=True,
        status_code=200,
        dependencies=[
            Depends(
                check_permissions(
                    openfga_permission=MAASResourceEntitlement.CAN_VIEW_MACHINES
                )
            )
        ],
    )
    async def list_machine_pci_devices(
        self,
        system_id: str,
        pagination_params: PaginationParams = Depends(),  # noqa: B008
        services: ServiceCollectionV3 = Depends(services),  # noqa: B008
    ) -> PciDevicesListResponse:
        pci_devices = await services.machines.list_machine_pci_devices(
            system_id=system_id,
            page=pagination_params.page,
            size=pagination_params.size,
        )
        return PciDevicesListResponse(
            items=[
                PciDeviceResponse.from_model(
                    pci_device=device,
                    self_base_hyperlink=f"{V3_API_PREFIX}/machines/{system_id}/pci_devices",
                )
                for device in pci_devices.items
            ],
            total=pci_devices.total,
            next=(
                f"{V3_API_PREFIX}/machines/{system_id}/pci_devices?"
                f"{pagination_params.to_next_href_format()}"
                if pci_devices.has_next(
                    pagination_params.page, pagination_params.size
                )
                else None
            ),
        )

    @handler(
        path="/machines/{system_id}/power_parameters",
        methods=["GET"],
        tags=TAGS,
        responses={
            200: {
                "model": PowerDriverResponse,
            },
            404: {"model": NotFoundBodyResponse},
        },
        response_model_exclude_none=True,
        status_code=200,
        dependencies=[
            Depends(
                check_permissions(
                    openfga_permission=MAASResourceEntitlement.CAN_EDIT_MACHINES
                )
            )
        ],
    )
    async def get_machine_power_parameters(
        self,
        system_id: str,
        services: ServiceCollectionV3 = Depends(services),  # noqa: B008
    ) -> PowerDriverResponse:
        bmc = await services.machines.get_bmc(system_id)
        if bmc is None:
            raise NotFoundException()

        return PowerDriverResponse.from_model(
            bmc=bmc,
            self_base_hyperlink=f"{V3_API_PREFIX}/machines/{system_id}/power_parameters",
        )


class MachineCommissioningHandler(Handler):
    """Machine commissioning API handler.

    Intentionally not registered: the port of machine commissioning to
    the v3 API is paused and incomplete. The endpoint has been moved
    from `MachinesHandler` to avoid exposing the incomplete endpoint.

    TODO: (APIv3 Commissioning) when this work is restarted, delete this
    handler and move `commission_machine` to `MachinesHandler`.
    """

    TAGS = ["Machines"]

    @handler(
        path="/machines/{system_id}:commission",
        methods=["POST"],
        tags=TAGS,
        responses={
            202: {
                "model": OperationResponse,
            },
            401: {"model": UnauthorizedBodyResponse},
            403: {"model": ForbiddenBodyResponse},
            404: {"model": NotFoundBodyResponse},
            409: {"model": ConflictBodyResponse},
            422: {"model": ValidationErrorBodyResponse},
        },
        response_model_exclude_none=True,
        status_code=202,
        dependencies=[Depends(check_authentication())],
    )
    async def commission_machine(
        self,
        system_id: str,
        services: Annotated[ServiceCollectionV3, Depends(services)],
        authenticated_user: Annotated[
            AuthenticatedUser,
            Depends(get_authenticated_user),
        ],
        commission_request: MachineCommissionRequest | None = None,
    ) -> OperationResponse:
        if commission_request is None:
            commission_request = MachineCommissionRequest()

        machine = await services.machines.get_one(
            query=QuerySpec(where=NodeClauseFactory.with_system_id(system_id))
        )

        if machine is None:
            raise NotFoundException(
                details=[
                    BaseExceptionDetail(
                        type=UNEXISTING_RESOURCE_VIOLATION_TYPE,
                        message=f"Machine with system_id '{system_id}' was not found.",
                    )
                ]
            )

        # Check if the authenticated user has the necessary permissions to edit the machine.
        fga_client = services.openfga_tuples.get_client()
        can_edit = await fga_client.can_edit_machines_in_pool(
            authenticated_user.id, machine.pool_id
        )
        if not can_edit:
            raise ForbiddenException(
                details=[
                    BaseExceptionDetail(
                        type=MISSING_PERMISSIONS_VIOLATION_TYPE,
                        message=f"The permission 'can_edit_machines' is required to commission machine '{system_id}'.",
                    )
                ]
            )
        if machine.locked:
            raise ConflictException(
                details=[
                    BaseExceptionDetail(
                        type=MACHINE_LOCKED_VIOLATION_TYPE,
                        message=f"Machine '{system_id}' cannot be commissioned because it is locked.",
                    )
                ]
            )

        if machine.status not in COMMISSIONABLE_STATUSES:
            raise ConflictException(
                details=[
                    BaseExceptionDetail(
                        type=INVALID_MACHINE_STATUS_VIOLATION_TYPE,
                        message=f"Machine '{system_id}' cannot be commissioned because it is in the {machine.status.name} status.",
                    )
                ]
            )

        if not machine.power_type:
            raise ConflictException(
                details=[
                    BaseExceptionDetail(
                        type=UNKNOWN_POWER_TYPE_VIOLATION_TYPE,
                        message=f"Machine '{system_id}' cannot be commissioned because its power type is not configured. Configure the power type before commissioning.",
                    )
                ]
            )

        if machine.architecture is None:
            raise ConflictException(
                details=[
                    BaseExceptionDetail(
                        type=MISSING_ARCHITECTURE_VIOLATION_TYPE,
                        message=f"Machine '{system_id}' cannot be commissioned because its architecture is not configured. Set the architecture before commissioning.",
                    )
                ]
            )
        if not await services.boot_resources.has_commissioning_resource(
            machine.architecture
        ):
            raise ConflictException(
                details=[
                    BaseExceptionDetail(
                        type=BOOT_RESOURCE_UNAVAILABLE_VIOLATION_TYPE,
                        message=f"Machine '{system_id}' cannot be commissioned because no commissioning boot image is available for its architecture '{machine.architecture}'.",
                    )
                ]
            )

        if await services.operations.has_active_operation_for_resource(
            resource_type=OperationResourceType.MACHINE,
            resource_id=machine.id,
        ):
            raise ConflictException(
                details=[
                    BaseExceptionDetail(
                        type=OPERATION_IN_PROGRESS_VIOLATION_TYPE,
                        message=f"Machine '{system_id}' cannot be commissioned because another operation is already in progress on it.",
                    )
                ]
            )

        await services.script_parameters.validate_commissioning_input(
            commissioning_scripts=commission_request.commissioning_scripts,
            testing_scripts=commission_request.testing_scripts,
            script_input=commission_request.script_input,
        )

        operation = await services.operations.create_accepted_operation(
            op_type=OperationType.MACHINE_COMMISSION,
            resource_id=machine.id,
            resource_type=OperationResourceType.MACHINE,
            parameters={
                "system_id": system_id,
                **commission_request.model_dump(),
            },
            user_id=authenticated_user.id,
        )
        return OperationResponse.from_model(
            operation=operation,
            self_base_hyperlink=f"{V3_API_PREFIX}/operations",
        )
