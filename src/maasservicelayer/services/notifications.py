# Copyright 2025-2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).

from maasservicelayer.builders.notifications import NotificationBuilder
from maasservicelayer.context import Context
from maasservicelayer.db.filters import QuerySpec
from maasservicelayer.db.repositories.notifications import (
    NotificationsRepository,
)
from maasservicelayer.exceptions.catalog import (
    BadRequestException,
    BaseExceptionDetail,
    NotFoundException,
)
from maasservicelayer.exceptions.constants import (
    PRECONDITION_FAILED,
    UNEXISTING_RESOURCE_VIOLATION_TYPE,
)
from maasservicelayer.models.auth import AuthenticatedUser
from maasservicelayer.models.base import ListResult
from maasservicelayer.models.notifications import Notification
from maasservicelayer.services.base import BaseService, ServiceCache
from maasservicelayer.services.openfga_tuples import OpenFGATupleService


class NotificationsService(
    BaseService[Notification, NotificationsRepository, NotificationBuilder]
):
    resource_logging_name = "notification"

    def __init__(
        self,
        context: Context,
        repository: NotificationsRepository,
        openfga_tuples_service: OpenFGATupleService,
        cache: ServiceCache | None = None,
    ):
        super().__init__(context, repository, cache)
        self.openfga_tuples_service = openfga_tuples_service

    async def list_all_for_user(
        self,
        page: int,
        size: int,
        user: AuthenticatedUser,
        query: QuerySpec | None = None,
    ) -> ListResult[Notification]:
        return await self.repository.list_all_for_user(
            page=page,
            size=size,
            user_id=user.id,
            is_admin=await self.openfga_tuples_service.get_client().can_view_notifications(
                user.id
            ),
            query=query,
        )

    async def list_active_for_user(
        self,
        page: int,
        size: int,
        user: AuthenticatedUser,
        query: QuerySpec | None = None,
    ) -> ListResult[Notification]:
        return await self.repository.list_active_for_user(
            page=page,
            size=size,
            user_id=user.id,
            is_admin=await self.openfga_tuples_service.get_client().can_view_notifications(
                user.id
            ),
            query=query,
        )

    async def get_by_id_for_user(
        self, notification_id: int, user: AuthenticatedUser
    ) -> Notification | None:
        return await self.repository.get_by_id_for_user(
            notification_id=notification_id,
            user_id=user.id,
            is_admin=await self.openfga_tuples_service.get_client().can_view_notifications(
                user.id
            ),
        )

    async def dismiss(
        self, notification_id: int, user: AuthenticatedUser
    ) -> None:
        notification = await self.get_by_id_for_user(notification_id, user)
        if notification is None:
            raise NotFoundException(
                details=[
                    BaseExceptionDetail(
                        type=UNEXISTING_RESOURCE_VIOLATION_TYPE,
                        message=f"Notification with id {notification_id} does not exist.",
                    )
                ]
            )
        if not notification.dismissable:
            raise BadRequestException(
                details=[
                    BaseExceptionDetail(
                        type=PRECONDITION_FAILED,
                        message="The notification is not dismissable.",
                    )
                ]
            )
        return await self.repository.create_notification_dismissal(
            notification_id=notification_id,
            user_id=user.id,
        )

    async def create_or_update(
        self, query: QuerySpec, builder: NotificationBuilder
    ) -> Notification:
        """Create a new notification or update an existing one.

        If the notification already exists, all the dismissal created for it will
        be deleted in order to notify the users again.
        """
        notification = await self.get_one(query)
        if not notification:
            return await self.create(builder)

        if notification.dismissable:
            await self.repository.delete_all_dismissal_for_notification(
                notification.id
            )
        return await self._update_resource(notification, builder)
