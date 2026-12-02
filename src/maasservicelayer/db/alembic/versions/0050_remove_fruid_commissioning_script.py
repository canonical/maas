# Copyright 2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).

"""Remove the Wedge FRUID commissioning script and its results.

Revision ID: 0050
Revises: 0049
Create Date: 2026-12-01 20:06:00.000000+00:00
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0050"
down_revision: str | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FRUID_SCRIPT_NAME = "maas-get-fruid-api-data"


def upgrade() -> None:
    conn = op.get_bind()
    script = sa.table(
        "maasserver_script",
        sa.column("id"),
        sa.column("name"),
        sa.column("default", sa.Boolean()),
    )
    script_result = sa.table("maasserver_scriptresult", sa.column("script_id"))
    removed_script_ids = sa.select(script.c.id).where(
        script.c.name == FRUID_SCRIPT_NAME, script.c.default.is_(True)
    )

    conn.execute(
        script_result.delete().where(
            script_result.c.script_id.in_(removed_script_ids)
        )
    )
    conn.execute(
        script.delete().where(
            script.c.name == FRUID_SCRIPT_NAME, script.c.default.is_(True)
        )
    )


def downgrade() -> None:
    # We do not support migration downgrade.
    pass
