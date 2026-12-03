#  Copyright 2026 Canonical Ltd.  This software is licensed under the
#  GNU Affero General Public License version 3 (see the file LICENSE).

"""Cascade delete revoked OIDC tokens when deleting users.

Revision ID: 0050
Revises: 0047
"""

from typing import Sequence

from alembic import op

revision: str = "0050"
down_revision: str | None = "0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "maasserver_oidcrevokedtoken_user_email_fkey",
        "maasserver_oidcrevokedtoken",
        type_="foreignkey",
    )
    op.create_foreign_key(
        None,
        "maasserver_oidcrevokedtoken",
        "auth_user",
        ["user_email"],
        ["username"],
        ondelete="CASCADE",
        initially="DEFERRED",
        deferrable=True,
    )


def downgrade() -> None:
    # We do not support migration downgrade.
    pass
