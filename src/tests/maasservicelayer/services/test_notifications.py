# Copyright 2025-2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).
from unittest.mock import Mock

import pytest

from maascommon.enums.notifications import NotificationCategoryEnum
from maascommon.openfga.base import MAASResourceEntitlement
from maasservicelayer.context import Context
from maasservicelayer.db.filters import QuerySpec
from maasservicelayer.db.repositories.notifications import (
    NotificationsClauseFactory,
    NotificationsRepository,
)
from maasservicelayer.exceptions.catalog import (
    BadRequestException,
    NotFoundException,
)
from maasservicelayer.models.auth import AuthenticatedUser
from maasservicelayer.models.notifications import Notification
from maasservicelayer.services import OpenFGATupleService
from maasservicelayer.services.notifications import NotificationsService
from tests.maasapiserver.fixtures.app import AsyncOpenFGAClientMock
from tests.maasservicelayer.services.base import ServiceCommonTests

TEST_NOTIFICATION = Notification(
    id=1,
    ident="deprecation_MD5_users",
    message="Foo is deprecated, please update",
    users=True,
    admins=False,
    context={},
    user_id=None,
    category=NotificationCategoryEnum.WARNING,
    dismissable=True,
)


@pytest.mark.asyncio
class TestCommonNotificationsService(ServiceCommonTests):
    @pytest.fixture
    def service_instance(self) -> NotificationsService:
        return NotificationsService(
            context=Context(),
            openfga_tuples_service=Mock(OpenFGATupleService),
            repository=Mock(NotificationsRepository),
        )

    @pytest.fixture
    def test_instance(self) -> Notification:
        return Notification(
            id=1,
            ident="deprecation_MD5_users",
            message="Foo is deprecated, please update",
            users=True,
            admins=False,
            context={},
            user_id=None,
            category=NotificationCategoryEnum.WARNING,
            dismissable=True,
        )


class TestNotificationsService:
    @pytest.fixture
    def notifications_repo_mock(self) -> Mock:
        return Mock(NotificationsRepository)

    @pytest.fixture
    def notifications_service(
        self, notifications_repo_mock: Mock
    ) -> NotificationsService:
        return NotificationsService(
            context=Context(),
            openfga_tuples_service=Mock(OpenFGATupleService),
            repository=notifications_repo_mock,
        )

    @pytest.fixture
    def auth_user(self) -> AuthenticatedUser:
        return AuthenticatedUser(id=1, username="foo")

    @pytest.mark.parametrize(
        "query",
        [
            None,
            QuerySpec(
                where=NotificationsClauseFactory.with_category(
                    NotificationCategoryEnum.WARNING
                )
            ),
        ],
    )
    async def test_list_all_for_user(
        self,
        notifications_repo_mock: Mock,
        notifications_service: NotificationsService,
        auth_user: AuthenticatedUser,
        query: QuerySpec | None,
    ) -> None:
        notifications_service.openfga_tuples_service.get_client.return_value = AsyncOpenFGAClientMock(
            {MAASResourceEntitlement.CAN_VIEW_NOTIFICATIONS}
        )
        notifications_repo_mock.list_all_for_user.return_value = []
        await notifications_service.list_all_for_user(
            page=1, size=2, user=auth_user, query=query
        )
        notifications_repo_mock.list_all_for_user.assert_called_once_with(
            page=1, size=2, user_id=auth_user.id, is_admin=True, query=query
        )

    @pytest.mark.parametrize(
        "query",
        [
            None,
            QuerySpec(
                where=NotificationsClauseFactory.with_category(
                    NotificationCategoryEnum.WARNING
                )
            ),
        ],
    )
    async def test_list_active_for_user(
        self,
        notifications_repo_mock: Mock,
        notifications_service: NotificationsService,
        auth_user: AuthenticatedUser,
        query: QuerySpec | None,
    ) -> None:
        notifications_service.openfga_tuples_service.get_client.return_value = AsyncOpenFGAClientMock(
            {MAASResourceEntitlement.CAN_VIEW_NOTIFICATIONS}
        )
        notifications_repo_mock.list_active_for_user.return_value = []
        await notifications_service.list_active_for_user(
            page=1, size=2, user=auth_user, query=query
        )
        notifications_repo_mock.list_active_for_user.assert_called_once_with(
            page=1, size=2, user_id=auth_user.id, is_admin=True, query=query
        )

    async def test_get_by_id_for_user(
        self,
        notifications_repo_mock: Mock,
        notifications_service: NotificationsService,
        auth_user: AuthenticatedUser,
    ) -> None:
        notifications_service.openfga_tuples_service.get_client.return_value = AsyncOpenFGAClientMock(
            None
        )
        notifications_repo_mock.get_by_id_for_user.return_value = (
            TEST_NOTIFICATION
        )
        await notifications_service.get_by_id_for_user(
            notification_id=1, user=auth_user
        )
        notifications_repo_mock.get_by_id_for_user.assert_called_once_with(
            notification_id=1, user_id=auth_user.id, is_admin=False
        )

    async def test_dismiss(
        self,
        notifications_repo_mock: Mock,
        notifications_service: NotificationsService,
        auth_user: AuthenticatedUser,
    ) -> None:
        notifications_service.openfga_tuples_service.get_client.return_value = AsyncOpenFGAClientMock(
            {MAASResourceEntitlement.CAN_VIEW_NOTIFICATIONS}
        )

        notifications_repo_mock.get_by_id_for_user.return_value = (
            TEST_NOTIFICATION
        )
        notifications_repo_mock.create_notification_dismissal.return_value = (
            None
        )
        await notifications_service.dismiss(notification_id=1, user=auth_user)
        notifications_repo_mock.create_notification_dismissal.assert_called_once_with(
            notification_id=1,
            user_id=auth_user.id,
        )

    async def test_dismiss_non_dismissable(
        self,
        notifications_repo_mock: Mock,
        notifications_service: NotificationsService,
        auth_user: AuthenticatedUser,
    ) -> None:
        notifications_service.openfga_tuples_service.get_client.return_value = AsyncOpenFGAClientMock(
            None
        )

        non_dismissable_notification = TEST_NOTIFICATION.model_copy()
        non_dismissable_notification.dismissable = False
        notifications_repo_mock.get_by_id_for_user.return_value = (
            non_dismissable_notification
        )
        notifications_repo_mock.create_notification_dismissal.return_value = (
            None
        )
        with pytest.raises(BadRequestException):
            await notifications_service.dismiss(
                notification_id=1, user=auth_user
            )
        notifications_repo_mock.create_notification_dismissal.assert_not_called()

    async def test_dismiss_not_found(
        self,
        notifications_repo_mock: Mock,
        notifications_service: NotificationsService,
        auth_user: AuthenticatedUser,
    ) -> None:
        notifications_service.openfga_tuples_service.get_client.return_value = AsyncOpenFGAClientMock(
            None
        )

        notifications_repo_mock.get_by_id_for_user.return_value = None
        with pytest.raises(NotFoundException):
            await notifications_service.dismiss(
                notification_id=1, user=auth_user
            )
        notifications_repo_mock.create_notification_dismissal.assert_not_called()

    async def test_create_or_update__create(
        self,
        notifications_repo_mock: Mock,
        notifications_service: NotificationsService,
    ) -> None:
        notifications_repo_mock.get_one.return_value = None

        notifications_repo_mock.create.return_value = TEST_NOTIFICATION

        await notifications_service.create_or_update(
            query=QuerySpec(), builder=Mock()
        )

        notifications_repo_mock.get_one.assert_called_once()
        notifications_repo_mock.create.assert_called_once()
        notifications_repo_mock.update_by_id.assert_not_called()

    async def test_create_or_update__update_dismissable(
        self,
        notifications_repo_mock: Mock,
        notifications_service: NotificationsService,
    ) -> None:
        notifications_repo_mock.get_one.return_value = TEST_NOTIFICATION

        notifications_repo_mock.update_by_id.return_value = TEST_NOTIFICATION

        await notifications_service.create_or_update(
            query=QuerySpec(), builder=Mock()
        )

        notifications_repo_mock.get_one.assert_called_once()
        notifications_repo_mock.create.assert_not_called()
        notifications_repo_mock.delete_all_dismissal_for_notification.assert_called_once()
        notifications_repo_mock.update_by_id.assert_called_once()

    async def test_create_or_update__update_non_dismissable(
        self,
        notifications_repo_mock: Mock,
        notifications_service: NotificationsService,
    ) -> None:
        notification = TEST_NOTIFICATION.model_copy()
        notification.dismissable = False
        notifications_repo_mock.get_one.return_value = notification

        notifications_repo_mock.update_by_id.return_value = notification

        await notifications_service.create_or_update(
            query=QuerySpec(), builder=Mock()
        )

        notifications_repo_mock.get_one.assert_called_once()
        notifications_repo_mock.create.assert_not_called()
        notifications_repo_mock.delete_all_dismissal_for_notification.assert_not_called()
        notifications_repo_mock.update_by_id.assert_called_once()
