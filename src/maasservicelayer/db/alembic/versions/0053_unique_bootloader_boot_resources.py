# Copyright 2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).

"""Merge duplicate bootloader resources and prevent new ones

Revision ID: 0053
Revises: 0050
Create Date: 2026-12-31 00:00:00.000000+00:00

"""

from typing import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0053"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TEMPORARY TABLE duplicate_bootloader ON COMMIT DROP AS
        SELECT id, kept_id
        FROM (
            SELECT
                id,
                min(id) OVER (PARTITION BY name, architecture) AS kept_id
            FROM maasserver_bootresource
            WHERE bootloader_type IS NOT NULL
        ) bootloader
        WHERE id <> kept_id
    """)
    op.execute("""
        CREATE TEMPORARY TABLE duplicate_bootloader_set ON COMMIT DROP AS
        SELECT id, kept_id
        FROM (
            SELECT
                rset.id,
                min(rset.id) OVER (
                    PARTITION BY
                        COALESCE(duplicate.kept_id, resource.id),
                        rset.version
                ) AS kept_id
            FROM maasserver_bootresourceset rset
            JOIN maasserver_bootresource resource
                ON resource.id = rset.resource_id
            LEFT JOIN duplicate_bootloader duplicate
                ON duplicate.id = resource.id
            WHERE resource.bootloader_type IS NOT NULL
        ) bootloader_set
        WHERE id <> kept_id
    """)
    # Each file was downloaded for only one of the copies, not always the same
    # one. Without its sync status, a region discards the file when it starts.
    op.execute("""
        INSERT INTO maasserver_bootresourcefilesync
            (created, updated, size, file_id, region_id)
        SELECT now(), now(), max(sync.size), kept_file.id, sync.region_id
        FROM duplicate_bootloader_set duplicate
        JOIN maasserver_bootresourcefile file
            ON file.resource_set_id = duplicate.id
        JOIN maasserver_bootresourcefilesync sync ON sync.file_id = file.id
        JOIN maasserver_bootresourcefile kept_file
            ON kept_file.resource_set_id = duplicate.kept_id
            AND kept_file.sha256 = file.sha256
        GROUP BY kept_file.id, sync.region_id
        ON CONFLICT (file_id, region_id) DO UPDATE
        SET size = GREATEST(
            maasserver_bootresourcefilesync.size, EXCLUDED.size
        )
    """)
    op.execute("""
        DELETE FROM maasserver_bootresourcefilesync sync
        USING
            maasserver_bootresourcefile file,
            duplicate_bootloader_set duplicate
        WHERE sync.file_id = file.id
            AND file.resource_set_id = duplicate.id
    """)
    op.execute("""
        DELETE FROM maasserver_bootresourcefile file
        USING duplicate_bootloader_set duplicate
        WHERE file.resource_set_id = duplicate.id
    """)
    op.execute("""
        DELETE FROM maasserver_bootresourceset rset
        USING duplicate_bootloader_set duplicate
        WHERE rset.id = duplicate.id
    """)
    # Keep the versions that only a duplicate has.
    op.execute("""
        UPDATE maasserver_bootresourceset rset
        SET resource_id = duplicate.kept_id
        FROM duplicate_bootloader duplicate
        WHERE rset.resource_id = duplicate.id
    """)
    op.execute("""
        DELETE FROM maasserver_bootresource resource
        USING duplicate_bootloader duplicate
        WHERE resource.id = duplicate.id
    """)
    # An index can't be created while foreign key checks are pending.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
    op.create_index(
        "maasserver_bootresource_bootloader_uniq",
        "maasserver_bootresource",
        ["name", "architecture"],
        unique=True,
        postgresql_where="bootloader_type IS NOT NULL",
    )


def downgrade() -> None:
    # We do not support migration downgrade.
    pass
