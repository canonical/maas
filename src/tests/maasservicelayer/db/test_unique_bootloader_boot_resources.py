# Copyright 2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).

from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
from django.db import connection
import pytest

from maasserver.enum import BOOT_RESOURCE_TYPE
from maasserver.models import BootResource
from maasserver.models.bootresourcefile import BootResourceFileSync
from maasserver.sqlalchemy import get_sqlalchemy_django_connection

migration = import_module(
    "maasservicelayer.db.alembic.versions.0053_unique_bootloader_boot_resources"
)

FILE_SIZE = 100
FILE_HASHES = {"grub.tar.xz": "a" * 64, "shim.tar.xz": "b" * 64}


def upgrade():
    connection = get_sqlalchemy_django_connection()
    with Operations.context(MigrationContext.configure(connection)):
        migration.upgrade()


@pytest.fixture
def make_bootloader(factory):
    def make(synced, version="1"):
        resource = factory.make_BootResource(
            rtype=BOOT_RESOURCE_TYPE.SYNCED,
            name="grub-efi-signed/uefi",
            architecture="amd64/generic",
            bootloader_type="uefi",
        )
        BootResource.objects.filter(id=resource.id).update(alias=None)
        resource_set = factory.make_BootResourceSet(resource, version=version)
        for filename, sha256 in FILE_HASHES.items():
            factory.make_BootResourceFile(
                resource_set,
                filename=filename,
                sha256=sha256,
                size=FILE_SIZE,
                synced=synced.get(filename),
            )
        return resource

    return make


@pytest.mark.usefixtures("maasdb")
class TestUniqueBootloaderBootResources:
    @pytest.fixture(autouse=True)
    def _drop_index(self, maasdb):
        with connection.cursor() as cursor:
            cursor.execute(
                "DROP INDEX maasserver_bootresource_bootloader_uniq"
            )

    def test_merges_duplicates_and_their_sync_status(
        self, factory, make_bootloader
    ):
        region1 = factory.make_RegionController()
        region2 = factory.make_RegionController()
        kept = make_bootloader(
            {
                "grub.tar.xz": [(region1, FILE_SIZE)],
                "shim.tar.xz": [(region1, 1)],
            }
        )
        make_bootloader({"shim.tar.xz": [(region1, FILE_SIZE)]})
        make_bootloader(
            {
                "grub.tar.xz": [(region2, FILE_SIZE)],
                "shim.tar.xz": [(region1, FILE_SIZE), (region2, FILE_SIZE)],
            }
        )

        upgrade()

        assert BootResource.objects.get() == kept
        synced = BootResourceFileSync.objects.values_list(
            "file__resource_set__resource",
            "file__filename",
            "region",
            "size",
        )
        assert sorted(synced) == sorted(
            (kept.id, filename, region.id, FILE_SIZE)
            for filename in FILE_HASHES
            for region in (region1, region2)
        )

    def test_keeps_versions_missing_from_the_first_copy(
        self, factory, make_bootloader
    ):
        region = factory.make_RegionController()
        synced = {filename: [(region, FILE_SIZE)] for filename in FILE_HASHES}
        kept = make_bootloader({}, version="1")
        make_bootloader(synced, version="2")
        make_bootloader({}, version="2")

        upgrade()

        assert BootResource.objects.get() == kept
        assert sorted(kept.sets.values_list("version", flat=True)) == [
            "1",
            "2",
        ]
        synced_files = BootResourceFileSync.objects.values_list(
            "file__resource_set__version", "file__filename", "size"
        )
        assert sorted(synced_files) == [
            ("2", filename, FILE_SIZE) for filename in sorted(FILE_HASHES)
        ]

    def test_keeps_other_boot_resources(self, factory, make_bootloader):
        bootloader = make_bootloader({})
        images = [
            factory.make_BootResource(
                rtype=BOOT_RESOURCE_TYPE.UPLOADED,
                name="custom",
                architecture="amd64/generic",
            )
            for _ in range(2)
        ]

        upgrade()

        assert set(BootResource.objects.all()) == {bootloader, *images}
