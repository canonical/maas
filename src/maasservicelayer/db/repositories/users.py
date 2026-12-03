# Copyright 2024-2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).

from typing import List, Type

from django.core import signing
from sqlalchemy import (
    delete,
    desc,
    distinct,
    func,
    insert,
    join,
    not_,
    select,
    Table,
    update,
)
from sqlalchemy.exc import IntegrityError, NoResultFound
from sqlalchemy.sql import Select
from sqlalchemy.sql.operators import and_, eq, gt

from maasservicelayer.builders.users import UserProfileBuilder
from maasservicelayer.constants import SYSTEM_USERS
from maasservicelayer.context import Context
from maasservicelayer.db.filters import Clause, ClauseFactory, QuerySpec
from maasservicelayer.db.mappers.default import DefaultDomainDataMapper
from maasservicelayer.db.repositories.base import BaseRepository
from maasservicelayer.db.tables import (
    NodeTable,
    RefreshTokenTable,
    SessionTable,
    SshKeyTable,
    UserGroupMembersView,
    UserGroupTable,
    UserProfileTable,
    UserTable,
)
from maasservicelayer.exceptions.catalog import (
    BaseExceptionDetail,
    NotFoundException,
)
from maasservicelayer.exceptions.constants import (
    UNEXISTING_RESOURCE_VIOLATION_TYPE,
)
from maasservicelayer.models.base import ListResult
from maasservicelayer.models.usergroups import UserGroup, UserGroupsByUser
from maasservicelayer.models.users import User, UserProfile, UserStatistics
from maasservicelayer.utils.date import utcnow


class UserClauseFactory(ClauseFactory):
    @classmethod
    def with_id(cls, id: int) -> Clause:
        return Clause(condition=eq(UserTable.c.id, id))

    @classmethod
    def with_ids(cls, ids: list[int]) -> Clause:
        return Clause(condition=UserTable.c.id.in_(ids))

    @classmethod
    def with_username(cls, username: str) -> Clause:
        return Clause(condition=eq(UserTable.c.username, username))

    @classmethod
    def with_username_or_email(cls, username_or_email: str) -> Clause:
        return UserClauseFactory.or_clauses(
            [
                Clause(
                    condition=eq(
                        func.lower(UserTable.c.username),
                        func.lower(username_or_email),
                    )
                ),
                Clause(
                    condition=eq(
                        func.lower(UserTable.c.email),
                        func.lower(username_or_email),
                    )
                ),
            ]
        )

    @classmethod
    def with_username_or_email_like(
        cls, username_or_email_like: str
    ) -> Clause:
        return UserClauseFactory.or_clauses(
            [
                Clause(
                    condition=UserTable.c.username.ilike(
                        f"%{username_or_email_like}%"
                    )
                ),
                Clause(
                    condition=UserTable.c.email.ilike(
                        f"%{username_or_email_like}%"
                    )
                ),
            ]
        )

    @classmethod
    def with_provider_id(cls, provider_id: int) -> Clause:
        return Clause(
            condition=eq(UserProfileTable.c.provider_id, provider_id),
            joins=[
                join(
                    UserTable,
                    UserProfileTable,
                    eq(UserTable.c.id, UserProfileTable.c.user_id),
                )
            ],
        )


class UsersRepository(BaseRepository[User]):
    def __init__(self, context: Context):
        super().__init__(context)
        self.userprofile_mapper = DefaultDomainDataMapper(UserProfileTable)

    def get_repository_table(self) -> Table:
        return UserTable

    def get_model_factory(self) -> Type[User]:
        return User

    def _get_user_id(self, session_data: str) -> int | None:
        signer = signing.TimestampSigner(
            key="<UNUSED>",
            salt="django.contrib.sessions.SessionStore",
            algorithm="sha256",
        )
        details = signer.unsign_object(
            session_data, serializer=signing.JSONSerializer
        )
        user_id = details.get("_auth_user_id")
        return None if user_id is None else int(user_id)

    async def find_by_sessionid(self, sessionid: str) -> User | None:
        stmt = (
            select(
                SessionTable.c.session_data,
            )
            .select_from(SessionTable)
            .filter(
                and_(
                    eq(SessionTable.c.session_key, sessionid),
                    gt(SessionTable.c.expire_date, utcnow()),
                )
            )
        )
        row = (await self.execute_stmt(stmt)).one_or_none()
        if not row:
            return None
        session_data = row[0]
        user_id = self._get_user_id(session_data)
        if not user_id:
            return None

        stmt = (
            select("*")
            .select_from(UserTable)
            .filter(eq(UserTable.c.id, user_id))
        )
        row = (await self.execute_stmt(stmt)).one_or_none()
        if not row:
            return None
        return User(**row._asdict())

    async def find_by_refresh_token(self, token_hash: str) -> User | None:
        stmt = (
            select(UserTable)
            .select_from(RefreshTokenTable)
            .join(UserTable, RefreshTokenTable.c.user_id == UserTable.c.id)
            .where(
                and_(
                    eq(RefreshTokenTable.c.token, token_hash),
                    gt(RefreshTokenTable.c.expires_at, utcnow()),
                )
            )
        )
        row = (await self.execute_stmt(stmt)).one_or_none()
        if not row:
            return None
        return User(**row._asdict())

    async def clear_all_sessions(self) -> None:
        await self.execute_stmt(delete(SessionTable))

    async def get_user_profile(self, username: str) -> UserProfile | None:
        stmt = (
            select(UserProfileTable)
            .select_from(UserProfileTable)
            .join(UserTable, eq(UserProfileTable.c.user_id, UserTable.c.id))
            .where(eq(UserTable.c.username, username))
            .limit(1)
        )
        row = (await self.execute_stmt(stmt)).one_or_none()
        if not row:
            return None
        return UserProfile(**row._asdict())

    async def create_profile(
        self, user_id: int, builder: UserProfileBuilder
    ) -> UserProfile:
        resource = self.userprofile_mapper.build_resource(builder)
        stmt = (
            insert(UserProfileTable)
            .returning(UserProfileTable)
            .values(**resource.get_values(), user_id=user_id)
        )
        try:
            profile = (await self.execute_stmt(stmt)).one()
        except IntegrityError:
            self._raise_already_existing_exception()
        return UserProfile(**profile._asdict())

    async def update_profile(
        self, user_id: int, builder: UserProfileBuilder
    ) -> UserProfile:
        resource = self.userprofile_mapper.build_resource(builder)
        stmt = (
            update(UserProfileTable)
            .where(eq(UserProfileTable.c.user_id, user_id))
            .returning(UserProfileTable)
            .values(**resource.get_values())
        )
        try:
            updated_profile = (await self.execute_stmt(stmt)).one()
        except IntegrityError:
            self._raise_already_existing_exception()
        except NoResultFound:
            raise NotFoundException(  # noqa: B904
                details=[
                    BaseExceptionDetail(
                        type=UNEXISTING_RESOURCE_VIOLATION_TYPE,
                        message=f"User with id '{id}' does not exist.",
                    )
                ]
            )
        return UserProfile(**updated_profile._asdict())

    async def delete_profile(self, user_id: int) -> UserProfile:
        stmt = (
            delete(UserProfileTable)
            .where(eq(UserProfileTable.c.user_id, user_id))
            .returning(UserProfileTable)
        )
        deleted_profile = (await self.execute_stmt(stmt)).one()
        return UserProfile(**deleted_profile._asdict())

    async def list(
        self, page: int, size: int, query: QuerySpec | None = None
    ) -> ListResult[User]:
        # Exclude the SYSTEM_USERS from the queries.
        total_stmt = (
            select(func.count())
            .select_from(UserTable)
            .where(not_(UserTable.c.username.in_(SYSTEM_USERS)))
        )
        if query:
            total_stmt = query.enrich_stmt(total_stmt)
        total = (await self.execute_stmt(total_stmt)).scalar_one()

        stmt = (
            select(self.get_repository_table())
            .select_from(self.get_repository_table())
            .where(not_(UserTable.c.username.in_(SYSTEM_USERS)))
            .order_by(desc(self.get_repository_table().c.id))
            .offset((page - 1) * size)
            .limit(size)
        )
        if query:
            stmt = query.enrich_stmt(stmt)

        result = (await self.execute_stmt(stmt)).all()
        return ListResult[User](
            items=[User(**row._asdict()) for row in result],
            total=total,
        )

    async def get_groups_for_users(
        self, user_ids: List[int]
    ) -> UserGroupsByUser:
        groups_by_user: dict[int, list[UserGroup]] = {
            user_id: [] for user_id in user_ids
        }
        if not user_ids:
            return UserGroupsByUser(groups_by_user=groups_by_user)

        stmt = (
            select(
                UserGroupMembersView.c.id.label("user_id"),
                UserGroupTable,
            )
            .select_from(
                join(
                    UserGroupMembersView,
                    UserGroupTable,
                    eq(UserGroupMembersView.c.group_id, UserGroupTable.c.id),
                )
            )
            .where(UserGroupMembersView.c.id.in_(user_ids))
            .order_by(UserGroupTable.c.name)
        )
        for row in (await self.execute_stmt(stmt)).all():
            row_data = row._asdict()
            user_id = row_data.pop("user_id")
            groups_by_user[user_id].append(UserGroup(**row_data))
        return UserGroupsByUser(groups_by_user=groups_by_user)

    async def count_by_provider(self, provider_id: int) -> int:
        stmt = (
            select(func.count())
            .select_from(UserProfileTable)
            .where(eq(UserProfileTable.c.provider_id, provider_id))
        )
        count = (await self.execute_stmt(stmt)).scalar_one()
        return count

    def _user_statistics_stmt(self) -> Select:
        return (
            select(
                UserTable.c.id,
                UserProfileTable.c.completed_intro,
                UserProfileTable.c.is_local,
                func.count(distinct(NodeTable.c.id)).label("machines_count"),
                func.count(distinct(SshKeyTable.c.id)).label("sshkeys_count"),
            )
            .select_from(UserTable)
            .join(
                UserProfileTable,
                eq(UserProfileTable.c.user_id, UserTable.c.id),
            )
            .join(
                NodeTable,
                eq(NodeTable.c.owner_id, UserTable.c.id),
                isouter=True,
            )
            .join(
                SshKeyTable,
                eq(SshKeyTable.c.user_id, UserTable.c.id),
                isouter=True,
            )
            .where(
                and_(
                    not_(UserTable.c.username.in_(SYSTEM_USERS)),
                    eq(UserTable.c.is_active, True),
                )
            )
            .group_by(
                UserTable.c.id,
                UserProfileTable.c.completed_intro,
                UserProfileTable.c.is_local,
            )
            .order_by(desc(UserTable.c.id))
        )

    async def list_statistics(
        self, page: int, size: int, query: QuerySpec
    ) -> ListResult[UserStatistics]:
        total_stmt = (
            select(func.count())
            .select_from(UserTable)
            .where(
                and_(
                    not_(UserTable.c.username.in_(SYSTEM_USERS)),
                    eq(UserTable.c.is_active, True),
                )
            )
        )
        total_stmt = query.enrich_stmt(total_stmt)
        total = (await self.execute_stmt(total_stmt)).scalar_one()
        stmt = (
            self._user_statistics_stmt().offset((page - 1) * size).limit(size)
        )
        stmt = query.enrich_stmt(stmt)

        result = (await self.execute_stmt(stmt)).all()
        return ListResult[UserStatistics](
            items=[UserStatistics(**row._asdict()) for row in result],
            total=total,
        )

    async def get_by_id_statistics(self, id: int) -> UserStatistics | None:
        stmt = self._user_statistics_stmt().where(eq(UserTable.c.id, id))
        result = (await self.execute_stmt(stmt)).one_or_none()
        if not result:
            return None
        return UserStatistics(**result._asdict())

    async def has_users(self) -> bool:
        stmt = (
            select(1)
            .where(not_(UserTable.c.username.in_(SYSTEM_USERS)))
            .limit(1)
        )
        result = (await self.execute_stmt(stmt)).one_or_none()
        return result is not None
