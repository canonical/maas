# Copyright 2015-2019 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).


import random
import re
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
import pytest

from maasserver.enum import (
    CACHE_MODE_TYPE,
    FILESYSTEM_GROUP_RAID_TYPES,
    FILESYSTEM_GROUP_TYPE,
    FILESYSTEM_TYPE,
    PARTITION_TABLE_TYPE,
)
from maasserver.models.blockdevice import MIN_BLOCK_DEVICE_SIZE
from maasserver.models.filesystem import Filesystem
from maasserver.models.filesystemgroup import (
    Bcache,
    BcacheManager,
    FilesystemGroup,
    get_raid_superblock_overhead,
    LVM_PE_SIZE,
    RAID,
    RAIDManager,
    VMFS,
    VolumeGroup,
    VolumeGroupManager,
)
from maasserver.models.partition import PARTITION_ALIGNMENT_SIZE
from maasserver.models.partitiontable import PARTITION_TABLE_EXTRA_SPACE
from maasserver.models.physicalblockdevice import PhysicalBlockDevice
from maasserver.models.virtualblockdevice import VirtualBlockDevice
from maasserver.permissions import NodePermission
from maasserver.testing.factory import factory
from maasserver.testing.orm import reload_objects
from maasserver.utils.converters import (
    machine_readable_bytes,
    round_size_to_nearest_block,
)
from maasserver.utils.orm import reload_object

MiB = 1024**2
GiB = 1024**3


@pytest.mark.parametrize(
    "member_size, overhead",
    [
        (512 * MiB, 2 * MiB),
        (1 * GiB, 2 * MiB),
        (3 * GiB, 3 * MiB),
        (100 * GiB, 65 * MiB),
        (200 * GiB, 129 * MiB),
        (10 * 1000**4, 129 * MiB),
    ],
)
def test_get_raid_superblock_overhead_matches_mdadm_data_offset(
    member_size, overhead
):
    assert get_raid_superblock_overhead(member_size) == overhead


@pytest.mark.parametrize(
    "model,type",
    [
        pytest.param(FilesystemGroup, None, id="FilesystemGroup"),
        pytest.param(
            VolumeGroup, FILESYSTEM_GROUP_TYPE.LVM_VG, id="VolumeGroup"
        ),
        pytest.param(RAID, FILESYSTEM_GROUP_TYPE.RAID_0, id="RAID"),
        pytest.param(Bcache, FILESYSTEM_GROUP_TYPE.BCACHE, id="Bcache"),
    ],
)
@pytest.mark.usefixtures("maasdb", "mock_openfga")
class TestManagersGetObjectOr404:
    """Tests for the `get_object_or_404` on the managers."""

    def test_raises_Http404_when_invalid_node(self, model, type):
        user = factory.make_admin()
        filesystem_group = factory.make_FilesystemGroup(group_type=type)
        with pytest.raises(Http404):
            model.objects.get_object_or_404(
                factory.make_name("system_id"),
                filesystem_group.id,
                user,
                NodePermission.view,
            )

    def test_raises_Http404_when_invalid_device(self, model, type):
        user = factory.make_admin()
        node = factory.make_Node()
        with pytest.raises(Http404):
            model.objects.get_object_or_404(
                node.system_id,
                random.randint(0, 100),
                user,
                NodePermission.view,
            )

    def test_view_raises_PermissionDenied_when_user_not_owner(
        self, model, type
    ):
        user = factory.make_User()
        node = factory.make_Node(owner=factory.make_User())
        filesystem_group = factory.make_FilesystemGroup(
            node=node, group_type=type
        )
        with pytest.raises(PermissionDenied):
            model.objects.get_object_or_404(
                node.system_id, filesystem_group.id, user, NodePermission.view
            )

    def test_view_returns_device_by_name(self, model, type):
        user = factory.make_User()
        node = factory.make_Node()
        filesystem_group = factory.make_FilesystemGroup(
            node=node, group_type=type
        )
        assert (
            filesystem_group.id
            == model.objects.get_object_or_404(
                node.system_id,
                filesystem_group.name,
                user,
                NodePermission.view,
            ).id
        )

    def test_view_returns_device_when_no_owner(self, model, type):
        user = factory.make_User()
        node = factory.make_Node()
        filesystem_group = factory.make_FilesystemGroup(
            node=node, group_type=type
        )
        assert (
            filesystem_group.id
            == model.objects.get_object_or_404(
                node.system_id, filesystem_group.id, user, NodePermission.view
            ).id
        )

    def test_view_returns_device_when_owner(self, model, type):
        user = factory.make_User()
        node = factory.make_Node(owner=user)
        filesystem_group = factory.make_FilesystemGroup(
            node=node, group_type=type
        )
        assert (
            filesystem_group.id
            == model.objects.get_object_or_404(
                node.system_id, filesystem_group.id, user, NodePermission.view
            ).id
        )

    def test_edit_raises_PermissionDenied_when_user_not_owner(
        self, model, type
    ):
        user = factory.make_User()
        node = factory.make_Node(owner=factory.make_User())
        filesystem_group = factory.make_FilesystemGroup(
            node=node, group_type=type
        )
        with pytest.raises(PermissionDenied):
            model.objects.get_object_or_404(
                node.system_id, filesystem_group.id, user, NodePermission.edit
            )

    def test_edit_returns_device_when_user_is_owner(self, model, type):
        user = factory.make_User()
        node = factory.make_Node(owner=user)
        filesystem_group = factory.make_FilesystemGroup(
            node=node, group_type=type
        )
        assert (
            filesystem_group.id
            == model.objects.get_object_or_404(
                node.system_id, filesystem_group.id, user, NodePermission.edit
            ).id
        )

    def test_admin_raises_PermissionDenied_when_user_requests_admin(
        self, model, type
    ):
        user = factory.make_User()
        node = factory.make_Node()
        filesystem_group = factory.make_FilesystemGroup(
            node=node, group_type=type
        )
        with pytest.raises(PermissionDenied):
            model.objects.get_object_or_404(
                node.system_id, filesystem_group.id, user, NodePermission.admin
            )

    def test_admin_returns_device_when_admin(self, model, type):
        user = factory.make_admin()
        node = factory.make_Node()
        filesystem_group = factory.make_FilesystemGroup(
            node=node, group_type=type
        )
        assert (
            filesystem_group.id
            == model.objects.get_object_or_404(
                node.system_id, filesystem_group.id, user, NodePermission.admin
            ).id
        )


@pytest.mark.usefixtures("maasdb", "mock_openfga")
class TestManagersFilterByBlockDevice:
    """Tests for the managers `filter_by_block_device`."""

    def test_volume_group_on_block_device(self):
        block_device = factory.make_PhysicalBlockDevice()
        filesystem = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.LVM_PV, block_device=block_device
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG, filesystems=[filesystem]
        )
        filesystem_groups = VolumeGroup.objects.filter_by_block_device(
            block_device
        )
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids

    def test_volume_group_on_partition(self):
        block_device = factory.make_PhysicalBlockDevice(size=10 * 1024**3)
        partition_table = factory.make_PartitionTable(
            block_device=block_device
        )
        partition = factory.make_Partition(
            size=5 * 1024**3, partition_table=partition_table
        )
        filesystem = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.LVM_PV, partition=partition
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG, filesystems=[filesystem]
        )
        filesystem_groups = VolumeGroup.objects.filter_by_block_device(
            block_device
        )
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids

    def test_volume_group_on_two_partitions(self):
        block_device = factory.make_PhysicalBlockDevice()
        partition_table = factory.make_PartitionTable(
            block_device=block_device
        )
        partition_one = factory.make_Partition(partition_table=partition_table)
        partition_two = factory.make_Partition(partition_table=partition_table)
        filesystem_one = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.LVM_PV, partition=partition_one
        )
        filesystem_two = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.LVM_PV, partition=partition_two
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG,
            filesystems=[filesystem_one, filesystem_two],
        )
        filesystem_groups = VolumeGroup.objects.filter_by_block_device(
            block_device
        )
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids

    def test_raid_on_block_devices(self):
        node = factory.make_Node()
        block_device_one = factory.make_PhysicalBlockDevice(node=node)
        filesystem_one = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.RAID, block_device=block_device_one
        )
        block_device_two = factory.make_PhysicalBlockDevice(node=node)
        filesystem_two = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.RAID, block_device=block_device_two
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_0,
            filesystems=[filesystem_one, filesystem_two],
        )
        filesystem_groups = RAID.objects.filter_by_block_device(
            block_device_one
        )
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids

    def test_raid_on_partitions(self):
        block_device = factory.make_PhysicalBlockDevice()
        partition_table = factory.make_PartitionTable(
            block_device=block_device
        )
        partition_one = factory.make_Partition(partition_table=partition_table)
        partition_two = factory.make_Partition(partition_table=partition_table)
        filesystem_one = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.RAID, partition=partition_one
        )
        filesystem_two = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.RAID, partition=partition_two
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_0,
            filesystems=[filesystem_one, filesystem_two],
        )
        filesystem_groups = RAID.objects.filter_by_block_device(block_device)
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids

    def test_bcache_on_block_devices(self):
        node = factory.make_Node()
        block_device_one = factory.make_PhysicalBlockDevice(node=node)
        cache_set = factory.make_CacheSet(block_device=block_device_one)
        block_device_two = factory.make_PhysicalBlockDevice(node=node)
        filesystem_backing = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.BCACHE_BACKING,
            block_device=block_device_two,
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.BCACHE,
            cache_mode=CACHE_MODE_TYPE.WRITEBACK,
            cache_set=cache_set,
            filesystems=[filesystem_backing],
        )
        filesystem_groups = Bcache.objects.filter_by_block_device(
            block_device_one
        )
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids

    def test_bcache_on_partitions(self):
        device_size = random.randint(
            MIN_BLOCK_DEVICE_SIZE * 4, MIN_BLOCK_DEVICE_SIZE * 1024
        )
        block_device = factory.make_PhysicalBlockDevice(
            size=device_size + PARTITION_TABLE_EXTRA_SPACE
        )
        partition_table = factory.make_PartitionTable(
            block_device=block_device
        )
        partition_one = factory.make_Partition(
            partition_table=partition_table, size=device_size // 2
        )
        partition_two = factory.make_Partition(
            partition_table=partition_table, size=device_size // 2
        )
        cache_set = factory.make_CacheSet(partition=partition_one)
        filesystem_backing = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.BCACHE_BACKING, partition=partition_two
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.BCACHE,
            cache_mode=CACHE_MODE_TYPE.WRITEBACK,
            cache_set=cache_set,
            filesystems=[filesystem_backing],
        )
        filesystem_groups = Bcache.objects.filter_by_block_device(block_device)
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids


@pytest.mark.usefixtures("maasdb", "mock_openfga")
class TestManagersFilterByNode:
    """Tests for the managers `filter_by_node`."""

    def test_volume_group_on_block_device(self):
        node = factory.make_Node()
        block_device = factory.make_PhysicalBlockDevice(node=node)
        filesystem = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.LVM_PV, block_device=block_device
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG, filesystems=[filesystem]
        )
        filesystem_groups = VolumeGroup.objects.filter_by_node(node)
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids

    def test_volume_group_on_partition(self):
        node = factory.make_Node()
        block_device = factory.make_PhysicalBlockDevice(node=node)
        partition_table = factory.make_PartitionTable(
            block_device=block_device
        )
        partition = factory.make_Partition(partition_table=partition_table)
        filesystem = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.LVM_PV, partition=partition
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG, filesystems=[filesystem]
        )
        filesystem_groups = VolumeGroup.objects.filter_by_node(node)
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids

    def test_volume_group_on_two_partitions(self):
        node = factory.make_Node()
        block_device = factory.make_PhysicalBlockDevice(node=node)
        partition_table = factory.make_PartitionTable(
            block_device=block_device
        )
        partition_one = factory.make_Partition(partition_table=partition_table)
        partition_two = factory.make_Partition(partition_table=partition_table)
        filesystem_one = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.LVM_PV, partition=partition_one
        )
        filesystem_two = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.LVM_PV, partition=partition_two
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG,
            filesystems=[filesystem_one, filesystem_two],
        )
        filesystem_groups = VolumeGroup.objects.filter_by_node(node)
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids

    def test_raid_on_block_devices(self):
        node = factory.make_Node()
        block_device_one = factory.make_PhysicalBlockDevice(node=node)
        filesystem_one = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.RAID, block_device=block_device_one
        )
        block_device_two = factory.make_PhysicalBlockDevice(node=node)
        filesystem_two = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.RAID, block_device=block_device_two
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_0,
            filesystems=[filesystem_one, filesystem_two],
        )
        filesystem_groups = RAID.objects.filter_by_node(node)
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids

    def test_raid_on_partitions(self):
        node = factory.make_Node()
        block_device = factory.make_PhysicalBlockDevice(node=node)
        partition_table = factory.make_PartitionTable(
            block_device=block_device
        )
        partition_one = factory.make_Partition(partition_table=partition_table)
        partition_two = factory.make_Partition(partition_table=partition_table)
        filesystem_one = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.RAID, partition=partition_one
        )
        filesystem_two = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.RAID, partition=partition_two
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_0,
            filesystems=[filesystem_one, filesystem_two],
        )
        filesystem_groups = RAID.objects.filter_by_node(node)
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids

    def test_bcache_on_block_devices(self):
        node = factory.make_Node()
        block_device_one = factory.make_PhysicalBlockDevice(node=node)
        cache_set = factory.make_CacheSet(block_device=block_device_one)
        block_device_two = factory.make_PhysicalBlockDevice(node=node)
        filesystem_backing = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.BCACHE_BACKING,
            block_device=block_device_two,
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.BCACHE,
            cache_mode=CACHE_MODE_TYPE.WRITEBACK,
            cache_set=cache_set,
            filesystems=[filesystem_backing],
        )
        filesystem_groups = Bcache.objects.filter_by_node(node)
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids

    def test_bcache_on_partitions(self):
        node = factory.make_Node()
        block_device = factory.make_PhysicalBlockDevice(node=node)
        partition_table = factory.make_PartitionTable(
            block_device=block_device
        )
        partition_one = factory.make_Partition(partition_table=partition_table)
        partition_two = factory.make_Partition(partition_table=partition_table)
        cache_set = factory.make_CacheSet(partition=partition_one)
        filesystem_backing = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.BCACHE_BACKING, partition=partition_two
        )
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.BCACHE,
            cache_mode=CACHE_MODE_TYPE.WRITEBACK,
            cache_set=cache_set,
            filesystems=[filesystem_backing],
        )
        filesystem_groups = Bcache.objects.filter_by_node(node)
        result_filesystem_group_ids = [
            fsgroup.id for fsgroup in filesystem_groups
        ]
        assert [filesystem_group.id] == result_filesystem_group_ids


@pytest.mark.usefixtures("maasdb", "mock_openfga")
class TestFilesystemGroupManager:
    """Tests for the `FilesystemGroupManager`."""

    def test_get_available_name_for_returns_next_idx(self):
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.BCACHE
        )
        filesystem_group.save()
        prefix = FilesystemGroup.get_name_prefix(filesystem_group.group_type)
        current_idx = int(filesystem_group.name.replace(prefix, ""))
        assert (
            f"{prefix}{current_idx + 1}"
            == FilesystemGroup.objects.get_available_name_for_node(
                filesystem_group.group_type,
                filesystem_group.get_node(),
            )
        )

    def test_get_available_name_for_ignores_bad_int(self):
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.BCACHE
        )
        filesystem_group.save()
        prefix = FilesystemGroup.get_name_prefix(filesystem_group.group_type)
        filesystem_group.name = "{}{}".format(prefix, factory.make_name("bad"))
        filesystem_group.save()
        assert (
            "%s0" % prefix
            == FilesystemGroup.objects.get_available_name_for_node(
                filesystem_group.group_type,
                filesystem_group.get_node(),
            )
        )

    def test_get_available_name_skips_block_device_names(self):
        node = factory.make_Node()
        prefix = FilesystemGroup.get_name_prefix(FILESYSTEM_GROUP_TYPE.BCACHE)
        # Create a PhysicalBlockDevice with name "bcache0" to simulate
        # a name that would collide with the auto-generated bcache name.
        factory.make_PhysicalBlockDevice(
            node=node,
            name=f"{prefix}0",
        )
        assert (
            f"{prefix}1"
            == FilesystemGroup.objects.get_available_name_for_node(
                FILESYSTEM_GROUP_TYPE.BCACHE,
                node,
            )
        )


@pytest.mark.usefixtures("maasdb", "mock_openfga")
class TestVolumeGroupManager:
    """Tests for the `VolumeGroupManager`."""

    def test_create_volume_group_with_name_and_uuid(self):
        block_device = factory.make_PhysicalBlockDevice()
        name = factory.make_name("vg")
        vguuid = "%s" % uuid4()
        volume_group = VolumeGroup.objects.create_volume_group(
            name, [block_device], [], uuid=vguuid
        )
        assert name == volume_group.name
        assert vguuid == volume_group.uuid

    def test_create_volume_group_with_block_devices(self):
        node = factory.make_Node()
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node) for _ in range(3)
        ]
        name = factory.make_name("vg")
        volume_group = VolumeGroup.objects.create_volume_group(
            name, block_devices, []
        )
        block_devices_in_vg = [
            filesystem.block_device.actual_instance
            for filesystem in volume_group.filesystems.all()
        ]
        assert sorted(block_devices, key=str) == sorted(
            block_devices_in_vg, key=str
        )

    def test_create_volume_group_with_partitions(self):
        node = factory.make_Node()
        block_device = factory.make_PhysicalBlockDevice(
            node=node,
            size=(MIN_BLOCK_DEVICE_SIZE * 3) + PARTITION_TABLE_EXTRA_SPACE,
        )
        partition_table = factory.make_PartitionTable(
            block_device=block_device
        )
        partitions = [
            partition_table.add_partition(size=MIN_BLOCK_DEVICE_SIZE)
            for _ in range(2)
        ]
        name = factory.make_name("vg")
        volume_group = VolumeGroup.objects.create_volume_group(
            name, [], partitions
        )
        partitions_in_vg = [
            filesystem.partition
            for filesystem in volume_group.filesystems.all()
        ]
        assert sorted(partitions, key=str) == sorted(partitions_in_vg, key=str)

    def test_create_volume_group_with_block_devices_and_partitions(self):
        node = factory.make_Node()
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node) for _ in range(3)
        ]
        block_device = factory.make_PhysicalBlockDevice(
            node=node,
            size=(MIN_BLOCK_DEVICE_SIZE * 3) + PARTITION_TABLE_EXTRA_SPACE,
        )
        partition_table = factory.make_PartitionTable(
            block_device=block_device
        )
        partitions = [
            partition_table.add_partition(size=MIN_BLOCK_DEVICE_SIZE)
            for _ in range(2)
        ]
        name = factory.make_name("vg")
        volume_group = VolumeGroup.objects.create_volume_group(
            name, block_devices, partitions
        )
        block_devices_in_vg = [
            filesystem.block_device.actual_instance
            for filesystem in volume_group.filesystems.all()
            if filesystem.block_device is not None
        ]
        partitions_in_vg = [
            filesystem.partition
            for filesystem in volume_group.filesystems.all()
            if filesystem.partition is not None
        ]
        assert sorted(block_devices, key=str) == sorted(
            block_devices_in_vg, key=str
        )
        assert sorted(partitions, key=str) == sorted(partitions_in_vg, key=str)


@pytest.mark.usefixtures("maasdb", "mock_openfga")
class TestFilesystemGroup:
    """Tests for the `FilesystemGroup` model."""

    def test_virtual_device_raises_AttributeError_for_lvm(self):
        fsgroup = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG
        )
        with pytest.raises(
            AttributeError,
            match="should not be called when group_type = LVM_VG",
        ):
            fsgroup.virtual_device  # noqa: B018

    def test_virtual_device_returns_VirtualBlockDevice_for_group(self):
        fsgroup = factory.make_FilesystemGroup(
            group_type=factory.pick_enum(
                FILESYSTEM_GROUP_TYPE, but_not=[FILESYSTEM_GROUP_TYPE.LVM_VG]
            )
        )
        assert (
            VirtualBlockDevice.objects.get(filesystem_group=fsgroup)
            == fsgroup.virtual_device
        )

    def test_get_numa_node_indexes_all_same(self):
        fsgroup = factory.make_FilesystemGroup(
            group_type=factory.pick_enum(
                FILESYSTEM_GROUP_TYPE, but_not=[FILESYSTEM_GROUP_TYPE.VMFS6]
            )
        )
        assert fsgroup.get_numa_node_indexes() == [0]

    def test_get_numa_node_indexes_multiple(self):
        node = factory.make_Node()
        numa_nodes = [
            node.default_numanode,
            factory.make_NUMANode(node=node),
            factory.make_NUMANode(node=node),
        ]
        block_devices = [
            factory.make_PhysicalBlockDevice(numa_node=numa_node)
            for numa_node in numa_nodes
        ]
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.LVM_PV, block_device=block_device
            )
            for block_device in block_devices
        ]
        fsgroup = factory.make_FilesystemGroup(
            node=node,
            filesystems=filesystems,
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG,
        )
        assert fsgroup.get_numa_node_indexes() == [0, 1, 2]

    def test_get_numa_node_indexes_nested(self):
        node = factory.make_Node()
        numa_nodes = [
            node.default_numanode,
            factory.make_NUMANode(node=node),
            factory.make_NUMANode(node=node),
            factory.make_NUMANode(node=node),
            factory.make_NUMANode(node=node),
        ]
        # 2 physical disks have filesystems on them directly
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.LVM_PV,
                block_device=factory.make_PhysicalBlockDevice(
                    numa_node=numa_node
                ),
            )
            for numa_node in numa_nodes[:2]
        ]

        # the 3 remaining disks are part of another filesystem group which gets
        # added to the first
        nested_filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.LVM_PV,
                block_device=factory.make_PhysicalBlockDevice(
                    numa_node=numa_node
                ),
            )
            for numa_node in numa_nodes[2:]
        ]
        nested_group = factory.make_FilesystemGroup(
            node=node,
            filesystems=nested_filesystems,
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG,
        )
        virtual_block_device = factory.make_VirtualBlockDevice(
            filesystem_group=nested_group
        )
        filesystems.append(
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.LVM_PV,
                block_device=virtual_block_device,
            )
        )

        fsgroup = factory.make_FilesystemGroup(
            node=node,
            filesystems=filesystems,
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG,
        )
        assert fsgroup.get_numa_node_indexes() == [0, 1, 2, 3, 4]

    def test_get_node_returns_first_filesystem_node(self):
        fsgroup = factory.make_FilesystemGroup()
        assert fsgroup.filesystems.first().get_node() == fsgroup.get_node()

    def test_get_node_returns_None_if_no_filesystems(self):
        fsgroup = FilesystemGroup()
        assert fsgroup.get_node() is None

    def test_get_size_returns_0_if_lvm_without_filesystems(self):
        fsgroup = FilesystemGroup(group_type=FILESYSTEM_GROUP_TYPE.LVM_VG)
        assert 0 == fsgroup.get_size()

    def test_get_size_returns_sum_of_all_filesystem_sizes_for_lvm(self):
        node = factory.make_Node()
        block_size = 4096
        total_size = 0
        filesystems = []
        for _ in range(3):
            size = random.randint(
                MIN_BLOCK_DEVICE_SIZE, MIN_BLOCK_DEVICE_SIZE**2
            )
            total_size += size
            block_device = factory.make_PhysicalBlockDevice(
                node=node, size=size, block_size=block_size
            )
            filesystems.append(
                factory.make_Filesystem(
                    fstype=FILESYSTEM_TYPE.LVM_PV, block_device=block_device
                )
            )
        fsgroup = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG, filesystems=filesystems
        )
        # Reserve one extent per filesystem for LVM headers.
        extents = (total_size // LVM_PE_SIZE) - 3
        assert extents * LVM_PE_SIZE == fsgroup.get_size()

    def test_get_size_returns_0_if_raid_without_filesystems(self):
        fsgroup = FilesystemGroup(group_type=FILESYSTEM_GROUP_TYPE.RAID_0)
        assert 0 == fsgroup.get_size()

    def test_get_size_returns_sum_of_disk_size_for_raid_0(self):
        node = factory.make_Node()
        small_size = random.randint(
            MIN_BLOCK_DEVICE_SIZE, MIN_BLOCK_DEVICE_SIZE**2
        )
        large_size = random.randint(small_size + 1, small_size + (10**5))
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(
                    node=node, size=small_size
                ),
            ),
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(
                    node=node, size=large_size
                ),
            ),
        ]
        fsgroup = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_0, filesystems=filesystems
        )
        assert (
            fsgroup.get_size()
            == (small_size + large_size)
            - get_raid_superblock_overhead(large_size) * 2
        )

    def test_get_size_returns_smallest_disk_size_for_raid_1(self):
        node = factory.make_Node()
        small_size = random.randint(
            MIN_BLOCK_DEVICE_SIZE, MIN_BLOCK_DEVICE_SIZE**2
        )
        large_size = random.randint(small_size + 1, small_size + (10**5))
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(
                    node=node, size=small_size
                ),
            ),
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(
                    node=node, size=large_size
                ),
            ),
        ]
        fsgroup = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_1, filesystems=filesystems
        )
        assert (
            small_size - get_raid_superblock_overhead(large_size)
            == fsgroup.get_size()
        )

    def test_get_size_returns_correct_disk_size_for_raid_5(self):
        node = factory.make_Node()
        small_size = random.randint(
            MIN_BLOCK_DEVICE_SIZE, MIN_BLOCK_DEVICE_SIZE**2
        )
        other_size = random.randint(small_size + 1, small_size + (10**5))
        number_of_raid_devices = random.randint(2, 9)
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(
                    node=node, size=small_size
                ),
            )
        ]
        for _ in range(number_of_raid_devices):
            filesystems.append(
                factory.make_Filesystem(
                    fstype=FILESYSTEM_TYPE.RAID,
                    block_device=factory.make_PhysicalBlockDevice(
                        node=node, size=other_size
                    ),
                )
            )
        # Spares are ignored and not taken into calculation.
        for _ in range(3):
            filesystems.append(
                factory.make_Filesystem(
                    fstype=FILESYSTEM_TYPE.RAID_SPARE,
                    block_device=factory.make_PhysicalBlockDevice(
                        node=node, size=other_size
                    ),
                )
            )
        fsgroup = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_5, filesystems=filesystems
        )
        assert (
            small_size - get_raid_superblock_overhead(other_size)
        ) * number_of_raid_devices == fsgroup.get_size()

    def test_get_size_returns_correct_disk_size_for_raid_6(self):
        node = factory.make_Node()
        small_size = random.randint(
            MIN_BLOCK_DEVICE_SIZE, MIN_BLOCK_DEVICE_SIZE**2
        )
        other_size = random.randint(small_size + 1, small_size + (10**5))
        number_of_raid_devices = random.randint(3, 9)
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(
                    node=node, size=small_size
                ),
            )
        ]
        for _ in range(number_of_raid_devices):
            filesystems.append(
                factory.make_Filesystem(
                    fstype=FILESYSTEM_TYPE.RAID,
                    block_device=factory.make_PhysicalBlockDevice(
                        node=node, size=other_size
                    ),
                )
            )
        # Spares are ignored and not taken into calculation.
        for _ in range(3):
            filesystems.append(
                factory.make_Filesystem(
                    fstype=FILESYSTEM_TYPE.RAID_SPARE,
                    block_device=factory.make_PhysicalBlockDevice(
                        node=node, size=other_size
                    ),
                )
            )
        fsgroup = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_6, filesystems=filesystems
        )
        assert (small_size - get_raid_superblock_overhead(other_size)) * (
            number_of_raid_devices - 1
        ) == fsgroup.get_size()

    @pytest.mark.skip(
        "XXX: GavinPanella 2015-12-04 bug=1522965: Fails spuriously."
    )
    def test_get_size_returns_correct_disk_size_for_raid_10(self):
        node = factory.make_Node()
        small_size = random.randint(
            MIN_BLOCK_DEVICE_SIZE, MIN_BLOCK_DEVICE_SIZE**2
        )
        other_size = random.randint(small_size + 1, small_size + (10**5))
        number_of_raid_devices = random.randint(3, 9)
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(
                    node=node, size=small_size
                ),
            )
        ]
        for _ in range(number_of_raid_devices):
            filesystems.append(
                factory.make_Filesystem(
                    fstype=FILESYSTEM_TYPE.RAID,
                    block_device=factory.make_PhysicalBlockDevice(
                        node=node, size=other_size
                    ),
                )
            )
        # Spares are ignored and not taken into calculation.
        for _ in range(3):
            filesystems.append(
                factory.make_Filesystem(
                    fstype=FILESYSTEM_TYPE.RAID_SPARE,
                    block_device=factory.make_PhysicalBlockDevice(
                        node=node, size=other_size
                    ),
                )
            )
        fsgroup = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_10, filesystems=filesystems
        )
        assert (small_size - get_raid_superblock_overhead(other_size)) * (
            number_of_raid_devices + 1
        ) // 2 == fsgroup.get_size()

    def test_get_size_returns_0_if_bcache_without_backing(self):
        fsgroup = FilesystemGroup(group_type=FILESYSTEM_GROUP_TYPE.BCACHE)
        assert 0 == fsgroup.get_size()

    def test_get_size_returns_size_of_backing_device_with_bcache(self):
        node = factory.make_Node()
        backing_size = random.randint(
            MIN_BLOCK_DEVICE_SIZE, MIN_BLOCK_DEVICE_SIZE**2
        )
        cache_set = factory.make_CacheSet(node=node)
        backing_block_device = factory.make_PhysicalBlockDevice(
            node=node, size=backing_size
        )
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.BCACHE_BACKING,
                block_device=backing_block_device,
            )
        ]
        fsgroup = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.BCACHE,
            cache_mode=CACHE_MODE_TYPE.WRITEBACK,
            cache_set=cache_set,
            filesystems=filesystems,
        )
        assert backing_size == fsgroup.get_size()

    def test_get_size_returns_total_size_with_vmfs(self):
        vmfs = factory.make_VMFS()
        assert vmfs.get_total_size() == vmfs.get_size()

    def test_get_total_size(self):
        vmfs = factory.make_VMFS()
        size = 0
        for fs in vmfs.filesystems.all():
            size += fs.get_size()
        assert size == vmfs.get_total_size()

    def test_is_lvm_returns_true_when_LVM_VG(self):
        fsgroup = FilesystemGroup(group_type=FILESYSTEM_GROUP_TYPE.LVM_VG)
        assert fsgroup.is_lvm()

    def test_is_lvm_returns_false_when_not_LVM_VG(self):
        fsgroup = FilesystemGroup(
            group_type=factory.pick_enum(
                FILESYSTEM_GROUP_TYPE, but_not=[FILESYSTEM_GROUP_TYPE.LVM_VG]
            )
        )
        assert not fsgroup.is_lvm()

    def test_is_raid_returns_true_for_all_raid_types(self):
        fsgroup = FilesystemGroup()
        for raid_type in FILESYSTEM_GROUP_RAID_TYPES:
            fsgroup.group_type = raid_type
            assert fsgroup.is_raid()

    def test_is_raid_returns_false_for_LVM_VG(self):
        fsgroup = FilesystemGroup(group_type=FILESYSTEM_GROUP_TYPE.LVM_VG)
        assert not fsgroup.is_raid()

    def test_is_raid_returns_false_for_BCACHE(self):
        fsgroup = FilesystemGroup(group_type=FILESYSTEM_GROUP_TYPE.BCACHE)
        assert not fsgroup.is_raid()

    def test_is_bcache_returns_true_when_BCACHE(self):
        fsgroup = FilesystemGroup(group_type=FILESYSTEM_GROUP_TYPE.BCACHE)
        assert fsgroup.is_bcache()

    def test_is_bcache_returns_false_when_not_BCACHE(self):
        fsgroup = FilesystemGroup(
            group_type=factory.pick_enum(
                FILESYSTEM_GROUP_TYPE, but_not=[FILESYSTEM_GROUP_TYPE.BCACHE]
            )
        )
        assert not fsgroup.is_bcache()

    def test_is_vmfs(self):
        vmfs = factory.make_VMFS()
        assert vmfs.is_vmfs()

    def test_creating_vmfs_automatically_creates_mounted_fs(self):
        part = factory.make_Partition()
        name = factory.make_name("datastore")
        vmfs = VMFS.objects.create_vmfs(name, [part])
        assert (
            "/vmfs/volumes/%s" % name
            == vmfs.virtual_device.get_effective_filesystem().mount_point
        )

    def test_can_save_new_filesystem_group_without_filesystems(self):
        fsgroup = FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG,
            name=factory.make_name("vg"),
        )
        fsgroup.save()
        assert fsgroup.id is not None
        assert fsgroup.filesystems.count() == 0

    def test_cannot_save_without_filesystems(self):
        fsgroup = FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG,
            name=factory.make_name("vg"),
        )
        fsgroup.save()
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['At least one filesystem must have "
                "been added.']}"
            ),
        ):
            fsgroup.save(force_update=True)

    def test_cannot_save_without_filesystems_from_different_nodes(self):
        filesystems = [factory.make_Filesystem(), factory.make_Filesystem()]
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['All added filesystems must belong to "
                "the same node.']}"
            ),
        ):
            factory.make_FilesystemGroup(
                group_type=FILESYSTEM_GROUP_TYPE.LVM_VG,
                filesystems=filesystems,
            )

    def test_cannot_save_volume_group_if_invalid_filesystem(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.LVM_PV,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            ),
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            ),
        ]
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['Volume group can only contain lvm "
                "physical volumes.']}"
            ),
        ):
            factory.make_FilesystemGroup(
                group_type=FILESYSTEM_GROUP_TYPE.LVM_VG,
                filesystems=filesystems,
            )

    def test_can_save_volume_group_if_valid_filesystems(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.LVM_PV,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            ),
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.LVM_PV,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            ),
        ]
        # Test is that this does not raise an exception.
        factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG, filesystems=filesystems
        )

    def test_cannot_save_volume_group_if_logical_volumes_larger(self):
        node = factory.make_Node()
        filesystem_one = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.LVM_PV,
            block_device=factory.make_PhysicalBlockDevice(node=node),
        )
        filesystem_two = factory.make_Filesystem(
            fstype=FILESYSTEM_TYPE.LVM_PV,
            block_device=factory.make_PhysicalBlockDevice(node=node),
        )
        filesystems = [filesystem_one, filesystem_two]
        volume_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG, filesystems=filesystems
        )
        factory.make_VirtualBlockDevice(
            size=volume_group.get_size(), filesystem_group=volume_group
        )
        filesystem_two.delete()
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "['Volume group cannot be smaller than its logical volumes.']"
            ),
        ):
            volume_group.save()

    def test_cannot_save_raid_0_with_less_than_2_raid_devices(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
        ]
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 0 must have at least 2 raid "
                "devices and no spares.']}"
            ),
        ):
            factory.make_FilesystemGroup(
                group_type=FILESYSTEM_GROUP_TYPE.RAID_0,
                filesystems=filesystems,
            )

    def test_cannot_save_raid_0_with_spare_raid_devices(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(2)
        ]
        filesystems.append(
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID_SPARE,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
        )
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 0 must have at least 2 raid "
                "devices and no spares.']}"
            ),
        ):
            factory.make_FilesystemGroup(
                group_type=FILESYSTEM_GROUP_TYPE.RAID_0,
                filesystems=filesystems,
            )

    def test_can_save_raid_0_with_exactly_2_raid_devices(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(2)
        ]
        # Test is that this does not raise an exception.
        factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_0, filesystems=filesystems
        )

    def test_can_save_raid_0_with_more_then_2_raid_devices(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(10)
        ]
        # Test is that this does not raise an exception.
        factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_0, filesystems=filesystems
        )

    def test_cannot_save_raid_1_with_less_than_2_raid_devices(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
        ]
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 1 must have at least 2 raid "
                "devices and any number of spares.']}"
            ),
        ):
            factory.make_FilesystemGroup(
                group_type=FILESYSTEM_GROUP_TYPE.RAID_1,
                filesystems=filesystems,
            )

    def test_can_save_raid_1_with_spare_raid_devices(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(2)
        ]
        filesystems.append(
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID_SPARE,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
        )
        # Test is that this does not raise an exception.
        factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_1, filesystems=filesystems
        )

    def test_can_save_raid_1_with_2_or_more_raid_devices(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(random.randint(2, 10))
        ]
        # Test is that this does not raise an exception.
        factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_1, filesystems=filesystems
        )

    def test_cannot_save_raid_5_with_less_than_3_raid_devices(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(random.randint(1, 2))
        ]
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 5 must have at least 3 raid "
                "devices and any number of spares.']}"
            ),
        ):
            factory.make_FilesystemGroup(
                group_type=FILESYSTEM_GROUP_TYPE.RAID_5,
                filesystems=filesystems,
            )

    def test_can_save_raid_5_with_3_or_more_raid_devices_and_spares(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(random.randint(3, 10))
        ]
        for _ in range(random.randint(1, 5)):
            filesystems.append(
                factory.make_Filesystem(
                    fstype=FILESYSTEM_TYPE.RAID_SPARE,
                    block_device=factory.make_PhysicalBlockDevice(node=node),
                )
            )
        # Test is that this does not raise an exception.
        factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_5, filesystems=filesystems
        )

    def test_cannot_save_raid_6_with_less_than_4_raid_devices(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(random.randint(1, 3))
        ]
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 6 must have at least 4 raid "
                "devices and any number of spares.']}"
            ),
        ):
            factory.make_FilesystemGroup(
                group_type=FILESYSTEM_GROUP_TYPE.RAID_6,
                filesystems=filesystems,
            )

    def test_can_save_raid_6_with_4_or_more_raid_devices_and_spares(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(random.randint(4, 10))
        ]
        for _ in range(random.randint(1, 5)):
            filesystems.append(
                factory.make_Filesystem(
                    fstype=FILESYSTEM_TYPE.RAID_SPARE,
                    block_device=factory.make_PhysicalBlockDevice(node=node),
                )
            )
        # Test is that this does not raise an exception.
        factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_6, filesystems=filesystems
        )

    def test_cannot_save_raid_10_with_less_than_3_raid_devices(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(random.randint(1, 2))
        ]
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 10 must have at least 3 raid "
                "devices and any number of spares.']}"
            ),
        ):
            factory.make_FilesystemGroup(
                group_type=FILESYSTEM_GROUP_TYPE.RAID_10,
                filesystems=filesystems,
            )

    def test_can_save_raid_10_with_3_raid_devices_and_spares(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(3)
        ]
        for _ in range(random.randint(1, 5)):
            filesystems.append(
                factory.make_Filesystem(
                    fstype=FILESYSTEM_TYPE.RAID_SPARE,
                    block_device=factory.make_PhysicalBlockDevice(node=node),
                )
            )
        # Test is that this does not raise an exception.
        factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_10, filesystems=filesystems
        )

    def test_can_save_raid_10_with_4_or_more_raid_devices_and_spares(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.RAID,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(random.randint(4, 10))
        ]
        for _ in range(random.randint(1, 5)):
            filesystems.append(
                factory.make_Filesystem(
                    fstype=FILESYSTEM_TYPE.RAID_SPARE,
                    block_device=factory.make_PhysicalBlockDevice(node=node),
                )
            )
        # Test is that this does not raise an exception.
        factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.RAID_10, filesystems=filesystems
        )

    def test_cannot_save_bcache_without_cache_set(self):
        node = factory.make_Node()
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.BCACHE_BACKING,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
        ]
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['Bcache requires an assigned cache set.']}"
            ),
        ):
            filesystem_group = factory.make_FilesystemGroup(
                group_type=FILESYSTEM_GROUP_TYPE.BCACHE,
                filesystems=filesystems,
            )
            filesystem_group.cache_set = None
            filesystem_group.save()

    def test_cannot_save_bcache_without_backing(self):
        node = factory.make_Node()
        cache_set = factory.make_CacheSet(node=node)
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['At least one filesystem must have "
                "been added.']}"
            ),
        ):
            factory.make_FilesystemGroup(
                group_type=FILESYSTEM_GROUP_TYPE.BCACHE,
                cache_set=cache_set,
                filesystems=[],
            )

    def test_cannot_save_bcache_with_logical_volume_as_backing(self):
        node = factory.make_Node()
        cache_set = factory.make_CacheSet(node=node)
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.BCACHE_BACKING,
                block_device=factory.make_VirtualBlockDevice(node=node),
            )
        ]
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['Bcache cannot use a logical volume as a "
                "backing device.']}"
            ),
        ):
            factory.make_FilesystemGroup(
                group_type=FILESYSTEM_GROUP_TYPE.BCACHE,
                cache_set=cache_set,
                filesystems=filesystems,
            )

    def test_can_save_bcache_with_cache_set_and_backing(self):
        node = factory.make_Node()
        cache_set = factory.make_CacheSet(node=node)
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.BCACHE_BACKING,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
        ]
        # Test is that this does not raise an exception.
        factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.BCACHE,
            cache_set=cache_set,
            filesystems=filesystems,
        )

    def test_cannot_save_bcache_with_multiple_backings(self):
        node = factory.make_Node()
        cache_set = factory.make_CacheSet(node=node)
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.BCACHE_BACKING,
                block_device=factory.make_PhysicalBlockDevice(node=node),
            )
            for _ in range(random.randint(2, 10))
        ]
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['Bcache can only contain one backing device.']}"
            ),
        ):
            factory.make_FilesystemGroup(
                group_type=FILESYSTEM_GROUP_TYPE.BCACHE,
                cache_set=cache_set,
                filesystems=filesystems,
            )

    def test_save_doesnt_overwrite_uuid(self):
        uuid = uuid4()
        fsgroup = factory.make_FilesystemGroup(uuid=uuid)
        assert "%s" % uuid == fsgroup.uuid

    def test_save_calls_create_or_update_for_when_filesystems_linked(
        self, mocker
    ):
        mock_create_or_update_for = mocker.patch.object(
            VirtualBlockDevice.objects, "create_or_update_for"
        )
        filesystem_group = factory.make_FilesystemGroup()
        mock_create_or_update_for.assert_called_once_with(filesystem_group)

    def test_save_doesnt_call_create_or_update_for_when_no_filesystems(
        self, mocker
    ):
        mock_create_or_update_for = mocker.patch.object(
            VirtualBlockDevice.objects, "create_or_update_for"
        )
        filesystem_group = FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG,
            name=factory.make_name("vg"),
        )
        filesystem_group.save()
        mock_create_or_update_for.assert_not_called()

    def test_get_lvm_allocated_size_and_get_lvm_free_space(self):
        """Check get_lvm_allocated_size and get_lvm_free_space methods."""
        backing_volume_size = machine_readable_bytes("10G")
        node = factory.make_Node()
        fsgroup = FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG,
            name=factory.make_name("vg"),
        )
        fsgroup.save()
        block_size = 4096
        for i in range(5):  # noqa: B007
            block_device = factory.make_BlockDevice(
                node=node, size=backing_volume_size, block_size=block_size
            )
            factory.make_Filesystem(
                filesystem_group=fsgroup,
                fstype=FILESYSTEM_TYPE.LVM_PV,
                block_device=block_device,
            )
        # Size should be 50 GB minus one extent per filesystem for LVM headers.
        pv_total_size = 50 * 1000**3
        extents = (pv_total_size // LVM_PE_SIZE) - 5
        usable_size = extents * LVM_PE_SIZE
        assert usable_size == fsgroup.get_size()

        # Allocate two VirtualBlockDevice's
        factory.make_VirtualBlockDevice(
            filesystem_group=fsgroup, size=35 * 1000**3
        )
        factory.make_VirtualBlockDevice(
            filesystem_group=fsgroup, size=5 * 1000**3
        )

        expected_size = round_size_to_nearest_block(
            40 * 1000**3, PARTITION_ALIGNMENT_SIZE, False
        )
        assert expected_size == fsgroup.get_lvm_allocated_size()
        assert usable_size - expected_size == fsgroup.get_lvm_free_space()

    def test_get_virtual_block_device_block_size_returns_backing_for_bc(self):
        # This test is not included in the scenario below
        # `TestFilesystemGroupGetVirtualBlockDeviceBlockSize` because it has
        # different logic that doesn't fit in the scenario.
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.BCACHE
        )
        filesystem = filesystem_group.get_bcache_backing_filesystem()
        assert (
            filesystem.get_block_size()
            == filesystem_group.get_virtual_block_device_block_size()
        )

    def test_delete_deletes_filesystems_not_block_devices(self):
        node = factory.make_Node()
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node) for _ in range(3)
        ]
        filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.LVM_PV, block_device=bd
            )
            for bd in block_devices
        ]
        filesystem_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG, filesystems=filesystems
        )
        filesystem_group.delete()
        deleted_filesystems = reload_objects(Filesystem, filesystems)
        kept_block_devices = reload_objects(PhysicalBlockDevice, block_devices)
        assert sorted([], key=str) == sorted(deleted_filesystems, key=str)
        assert sorted(block_devices, key=str) == sorted(
            kept_block_devices, key=str
        )

    def test_delete_deletes_lvm_without_lvs_on_raid(self):
        node = factory.make_Node()
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node) for _ in range(3)
        ]
        raid = RAID.objects.create_raid(
            level=FILESYSTEM_GROUP_TYPE.RAID_0,
            block_devices=block_devices,
        )
        VolumeGroup.objects.create_volume_group(
            factory.make_name(),
            block_devices=[raid.virtual_device],
            partitions=[],
        )
        raid.delete()
        assert reload_object(raid) is None

    def test_delete_cannot_delete_volume_group_with_logical_volumes(self):
        volume_group = factory.make_FilesystemGroup(
            group_type=FILESYSTEM_GROUP_TYPE.LVM_VG
        )
        factory.make_VirtualBlockDevice(
            size=volume_group.get_size(), filesystem_group=volume_group
        )
        with pytest.raises(ValidationError) as error:
            volume_group.delete()
        assert (
            "This volume group has logical volumes; it cannot be deleted."
            == error.value.message
        )

    def test_delete_deletes_virtual_block_device(self):
        filesystem_group = factory.make_FilesystemGroup(
            group_type=factory.pick_enum(
                FILESYSTEM_GROUP_TYPE, but_not=[FILESYSTEM_GROUP_TYPE.LVM_VG]
            )
        )
        virtual_device = filesystem_group.virtual_device
        filesystem_group.delete()
        assert reload_object(virtual_device) is None


@pytest.mark.parametrize(
    "group_type,name",
    [
        pytest.param(FILESYSTEM_GROUP_TYPE.LVM_VG, "volume group"),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_0, "RAID"),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_1, "RAID"),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_5, "RAID"),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_6, "RAID"),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_10, "RAID"),
        pytest.param(FILESYSTEM_GROUP_TYPE.BCACHE, "Bcache"),
        pytest.param(FILESYSTEM_GROUP_TYPE.VMFS6, "VMFS"),
    ],
)
@pytest.mark.usefixtures("maasdb", "mock_openfga")
class TestFilesystemGroupGetNiceName:
    def test_returns_prefix(self, group_type, name):
        filesystem_group = factory.make_FilesystemGroup(group_type=group_type)
        assert name == filesystem_group.get_nice_name()


@pytest.mark.parametrize(
    "group_type,prefix",
    [
        pytest.param(FILESYSTEM_GROUP_TYPE.LVM_VG, "vg"),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_0, "md"),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_1, "md"),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_5, "md"),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_6, "md"),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_10, "md"),
        pytest.param(FILESYSTEM_GROUP_TYPE.BCACHE, "bcache"),
        pytest.param(FILESYSTEM_GROUP_TYPE.VMFS6, "vmfs"),
    ],
)
@pytest.mark.usefixtures("maasdb", "mock_openfga")
class TestFilesystemGroupGetNamePrefix:
    def test_returns_prefix(self, group_type, prefix):
        assert prefix == FilesystemGroup.get_name_prefix(group_type)


@pytest.mark.parametrize(
    "group_type,block_size",
    [
        pytest.param(FILESYSTEM_GROUP_TYPE.LVM_VG, 4096),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_0, 512),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_1, 512),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_5, 512),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_6, 512),
        pytest.param(FILESYSTEM_GROUP_TYPE.RAID_10, 512),
        pytest.param(FILESYSTEM_GROUP_TYPE.VMFS6, 1024),
        # For BCACHE see
        # `test_get_virtual_block_device_block_size_returns_backing_for_bc`
        # above.
    ],
)
@pytest.mark.usefixtures("maasdb", "mock_openfga")
class TestFilesystemGroupGetVirtualBlockDeviceBlockSize:
    def test_returns_block_size(self, group_type, block_size):
        filesystem_group = factory.make_FilesystemGroup(group_type=group_type)
        assert (
            block_size
            == filesystem_group.get_virtual_block_device_block_size()
        )


@pytest.mark.usefixtures("maasdb", "mock_openfga")
class TestVolumeGroup:
    def test_objects_is_VolumeGroupManager(self):
        assert isinstance(VolumeGroup.objects, VolumeGroupManager)

    def test_group_type_set_to_LVM_VG(self):
        obj = VolumeGroup()
        assert FILESYSTEM_GROUP_TYPE.LVM_VG == obj.group_type

    def test_update_block_devices_and_partitions(self):
        node = factory.make_Node()
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node) for _ in range(3)
        ]
        new_block_device = factory.make_PhysicalBlockDevice(node=node)
        partition_block_device = factory.make_PhysicalBlockDevice(
            node=node,
            size=(MIN_BLOCK_DEVICE_SIZE * 4) + PARTITION_TABLE_EXTRA_SPACE,
        )
        partition_table = factory.make_PartitionTable(
            block_device=partition_block_device
        )
        partitions = [
            partition_table.add_partition(size=MIN_BLOCK_DEVICE_SIZE)
            for _ in range(2)
        ]
        new_partition = partition_table.add_partition(
            size=MIN_BLOCK_DEVICE_SIZE
        )
        initial_bd_filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.LVM_PV, block_device=bd
            )
            for bd in block_devices
        ]
        initial_part_filesystems = [
            factory.make_Filesystem(
                fstype=FILESYSTEM_TYPE.LVM_PV, partition=part
            )
            for part in partitions
        ]
        volume_group = factory.make_VolumeGroup(
            filesystems=initial_bd_filesystems + initial_part_filesystems
        )
        deleted_block_device = block_devices[0]
        updated_block_devices = [new_block_device] + block_devices[1:]
        deleted_partition = partitions[0]
        update_partitions = [new_partition] + partitions[1:]
        volume_group.update_block_devices_and_partitions(
            updated_block_devices, update_partitions
        )
        assert deleted_block_device.get_effective_filesystem() is None
        assert deleted_partition.get_effective_filesystem() is None
        assert (
            volume_group.id
            == new_block_device.get_effective_filesystem().filesystem_group.id
        )
        assert (
            volume_group.id
            == new_partition.get_effective_filesystem().filesystem_group.id
        )
        for device in block_devices[1:] + partitions[1:]:
            assert (
                volume_group.id
                == device.get_effective_filesystem().filesystem_group.id
            )

    def test_create_logical_volume(self):
        volume_group = factory.make_VolumeGroup()
        name = factory.make_name()
        vguuid = "%s" % uuid4()
        size = random.randint(MIN_BLOCK_DEVICE_SIZE, volume_group.get_size())
        logical_volume = volume_group.create_logical_volume(
            name=name, uuid=vguuid, size=size
        )
        logical_volume = reload_object(logical_volume)
        expected_size = round_size_to_nearest_block(
            size, PARTITION_ALIGNMENT_SIZE, False
        )
        assert logical_volume.name == name
        assert logical_volume.uuid == vguuid
        assert logical_volume.size == expected_size
        assert (
            logical_volume.block_size
            == volume_group.get_virtual_block_device_block_size()
        )


@pytest.mark.usefixtures("maasdb", "mock_openfga")
class TestRAID:
    def test_objects_is_RAIDManager(self):
        assert isinstance(RAID.objects, RAIDManager)

    def test_init_raises_ValueError_if_group_type_not_set_to_raid_type(self):
        with pytest.raises(ValueError):
            RAID(group_type=FILESYSTEM_GROUP_TYPE.LVM_VG)

    def test_create_raid(self):
        node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(10)
        ]
        for bd in block_devices[5:]:
            factory.make_PartitionTable(block_device=bd)
        partitions = [
            bd.get_partitiontable().add_partition() for bd in block_devices[5:]
        ]
        spare_block_device = block_devices[0]
        spare_partition = partitions[0]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_6,
            uuid=uuid,
            block_devices=block_devices[1:5],
            partitions=partitions[1:],
            spare_devices=[spare_block_device],
            spare_partitions=[spare_partition],
        )
        assert "md0" == raid.name
        assert (
            6
            * (partitions[1].size - get_raid_superblock_overhead(device_size))
            == raid.get_size()
        )
        assert FILESYSTEM_GROUP_TYPE.RAID_6 == raid.group_type
        assert uuid == raid.uuid
        assert 10 == raid.filesystems.count()
        assert (
            8 == raid.filesystems.filter(fstype=FILESYSTEM_TYPE.RAID).count()
        )
        assert (
            2
            == raid.filesystems.filter(
                fstype=FILESYSTEM_TYPE.RAID_SPARE
            ).count()
        )

    def test_create_raid_auto_name_with_multiple_nodes(self):
        node_a = factory.make_Node()
        node_b = factory.make_Node()
        # Pre-occupy md0 on node_b — a buggy implementation would pick this
        # up and incorrectly skip to md1 for node_a's first RAID.
        RAID.objects.create_raid(
            block_devices=[
                factory.make_PhysicalBlockDevice(node=node_b) for _ in range(2)
            ],
            level=FILESYSTEM_GROUP_TYPE.RAID_1,
        )
        raid0 = RAID.objects.create_raid(
            block_devices=[
                factory.make_PhysicalBlockDevice(node=node_a) for _ in range(2)
            ],
            level=FILESYSTEM_GROUP_TYPE.RAID_1,
        )
        assert "md0" == raid0.virtual_device.name
        raid1 = RAID.objects.create_raid(
            block_devices=[
                factory.make_PhysicalBlockDevice(node=node_a) for _ in range(2)
            ],
            level=FILESYSTEM_GROUP_TYPE.RAID_1,
        )
        assert "md1" == raid1.virtual_device.name

    def test_create_raid_0_with_a_spare_fails(self):
        node = factory.make_Node()
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=10 * 1000**4)
            for _ in range(10)
        ]
        uuid = str(uuid4())
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 0 must have at least 2 raid "
                "devices and no spares.']}"
            ),
        ):
            RAID.objects.create_raid(
                name="md0",
                level=FILESYSTEM_GROUP_TYPE.RAID_0,
                uuid=uuid,
                block_devices=block_devices[1:],
                partitions=[],
                spare_devices=block_devices[:1],
                spare_partitions=[],
            )

    def test_create_raid_without_devices_fails(self):
        uuid = str(uuid4())
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['At least one filesystem must have been "
                "added.']}"
            ),
        ):
            RAID.objects.create_raid(
                name="md0",
                level=FILESYSTEM_GROUP_TYPE.RAID_0,
                uuid=uuid,
                block_devices=[],
                partitions=[],
                spare_devices=[],
                spare_partitions=[],
            )

    def test_create_raid_0_with_one_element_fails(self):
        node = factory.make_Node()
        block_device = factory.make_PhysicalBlockDevice(node=node)
        uuid = str(uuid4())
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 0 must have at least 2 raid "
                "devices and no spares.']}"
            ),
        ):
            RAID.objects.create_raid(
                name="md0",
                level=FILESYSTEM_GROUP_TYPE.RAID_0,
                uuid=uuid,
                block_devices=[block_device],
                partitions=[],
                spare_devices=[],
                spare_partitions=[],
            )

    def test_create_raid_1_with_spares(self):
        node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(10)
        ]
        for bd in block_devices[5:]:
            factory.make_PartitionTable(block_device=bd)
        partitions = [
            bd.get_partitiontable().add_partition() for bd in block_devices[5:]
        ]
        # Partition size will be smaller than the disk, because of overhead.
        spare_block_device = block_devices[0]
        spare_partition = partitions[0]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_1,
            uuid=uuid,
            block_devices=block_devices[1:5],
            partitions=partitions[1:],
            spare_devices=[spare_block_device],
            spare_partitions=[spare_partition],
        )
        assert "md0" == raid.name
        assert (
            partitions[1].size - get_raid_superblock_overhead(device_size)
            == raid.get_size()
        )
        assert FILESYSTEM_GROUP_TYPE.RAID_1 == raid.group_type
        assert uuid == raid.uuid
        assert 10 == raid.filesystems.count()
        assert (
            8 == raid.filesystems.filter(fstype=FILESYSTEM_TYPE.RAID).count()
        )
        assert (
            2
            == raid.filesystems.filter(
                fstype=FILESYSTEM_TYPE.RAID_SPARE
            ).count()
        )

    def test_create_raid_1_with_one_element_fails(self):
        node = factory.make_Node()
        block_device = factory.make_PhysicalBlockDevice(node=node)
        uuid = str(uuid4())
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 1 must have at least 2 raid "
                "devices and any number of spares.']}"
            ),
        ):
            RAID.objects.create_raid(
                name="md0",
                level=FILESYSTEM_GROUP_TYPE.RAID_1,
                uuid=uuid,
                block_devices=[block_device],
                partitions=[],
                spare_devices=[],
                spare_partitions=[],
            )

    def test_create_raid_5_with_spares(self):
        node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(10)
        ]
        for bd in block_devices[5:]:
            factory.make_PartitionTable(block_device=bd)
        partitions = [
            bd.get_partitiontable().add_partition() for bd in block_devices[5:]
        ]
        spare_block_device = block_devices[0]
        spare_partition = partitions[0]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_5,
            uuid=uuid,
            block_devices=block_devices[1:5],
            partitions=partitions[1:],
            spare_devices=[spare_block_device],
            spare_partitions=[spare_partition],
        )
        assert "md0" == raid.name
        assert (
            7
            * (partitions[1].size - get_raid_superblock_overhead(device_size))
            == raid.get_size()
        )
        assert FILESYSTEM_GROUP_TYPE.RAID_5 == raid.group_type
        assert uuid == raid.uuid
        assert 10 == raid.filesystems.count()
        assert (
            8 == raid.filesystems.filter(fstype=FILESYSTEM_TYPE.RAID).count()
        )
        assert (
            2
            == raid.filesystems.filter(
                fstype=FILESYSTEM_TYPE.RAID_SPARE
            ).count()
        )

    def test_create_raid_5_with_2_elements_fails(self):
        node = factory.make_Node()
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=10 * 1000**4)
            for _ in range(2)
        ]
        uuid = str(uuid4())
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 5 must have at least 3 raid "
                "devices and any number of spares.']}"
            ),
        ):
            RAID.objects.create_raid(
                name="md0",
                level=FILESYSTEM_GROUP_TYPE.RAID_5,
                uuid=uuid,
                block_devices=block_devices,
                partitions=[],
                spare_devices=[],
                spare_partitions=[],
            )

    def test_create_raid_6_with_3_elements_fails(self):
        node = factory.make_Node()
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node) for _ in range(3)
        ]
        uuid = str(uuid4())
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 6 must have at least 4 raid "
                "devices and any number of spares.']}"
            ),
        ):
            RAID.objects.create_raid(
                name="md0",
                level=FILESYSTEM_GROUP_TYPE.RAID_6,
                uuid=uuid,
                block_devices=block_devices,
                partitions=[],
                spare_devices=[],
                spare_partitions=[],
            )

    def test_create_raid_10_with_2_elements_fails(self):
        node = factory.make_Node()
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node) for _ in range(2)
        ]
        uuid = str(uuid4())
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 10 must have at least 3 raid "
                "devices and any number of spares.']}"
            ),
        ):
            RAID.objects.create_raid(
                name="md0",
                level=FILESYSTEM_GROUP_TYPE.RAID_10,
                uuid=uuid,
                block_devices=block_devices,
                partitions=[],
                spare_devices=[],
                spare_partitions=[],
            )

    def test_create_raid_with_block_device_from_other_node_fails(self):
        node1 = factory.make_Node()
        node2 = factory.make_Node()
        block_devices_1 = [
            factory.make_PhysicalBlockDevice(node=node1) for _ in range(5)
        ]
        block_devices_2 = [
            factory.make_PhysicalBlockDevice(node=node2) for _ in range(5)
        ]
        uuid = str(uuid4())
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['All added filesystems must belong to the "
                "same node.']}"
            ),
        ):
            RAID.objects.create_raid(
                name="md0",
                level=FILESYSTEM_GROUP_TYPE.RAID_1,
                uuid=uuid,
                block_devices=block_devices_1 + block_devices_2,
                partitions=[],
                spare_devices=[],
                spare_partitions=[],
            )

    def test_add_device_to_array(self):
        node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(10)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_5,
            uuid=uuid,
            block_devices=block_devices,
        )
        device = factory.make_PhysicalBlockDevice(node=node, size=device_size)
        raid.add_device(device, FILESYSTEM_TYPE.RAID)
        assert 11 == raid.filesystems.count()
        assert (
            10 * (device_size - get_raid_superblock_overhead(device_size))
            == raid.get_size()
        )

    def test_add_spare_device_to_array(self):
        node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(10)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_5,
            uuid=uuid,
            block_devices=block_devices,
        )
        device = factory.make_PhysicalBlockDevice(node=node, size=device_size)
        raid.add_device(device, FILESYSTEM_TYPE.RAID_SPARE)
        assert 11 == raid.filesystems.count()
        assert (
            9 * (device_size - get_raid_superblock_overhead(device_size))
            == raid.get_size()
        )

    def test_add_partition_to_array(self):
        node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(10)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_5,
            uuid=uuid,
            block_devices=block_devices,
        )
        partition = factory.make_PartitionTable(
            block_device=factory.make_PhysicalBlockDevice(
                node=node, size=device_size
            )
        ).add_partition()
        raid.add_partition(partition, FILESYSTEM_TYPE.RAID)
        assert 11 == raid.filesystems.count()
        assert (
            10 * (partition.size - get_raid_superblock_overhead(device_size))
            == raid.get_size()
        )

    def test_add_spare_partition_to_array(self):
        node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(10)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_5,
            uuid=uuid,
            block_devices=block_devices,
        )
        partition = factory.make_PartitionTable(
            block_device=factory.make_PhysicalBlockDevice(
                node=node, size=device_size
            )
        ).add_partition()
        raid.add_partition(partition, FILESYSTEM_TYPE.RAID_SPARE)
        assert 11 == raid.filesystems.count()
        assert (
            9 * (partition.size - get_raid_superblock_overhead(device_size))
            == raid.get_size()
        )

    def test_add_device_from_another_node_to_array_fails(self):
        node = factory.make_Node()
        other_node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(10)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_5,
            uuid=uuid,
            block_devices=block_devices,
        )
        device = factory.make_PhysicalBlockDevice(
            node=other_node, size=device_size
        )
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "['Device needs to be attached to the same node config as "
                "the rest of the array.']"
            ),
        ):
            raid.add_device(device, FILESYSTEM_TYPE.RAID)
        assert 10 == raid.filesystems.count()  # Still 10 devices
        assert (
            9 * (device_size - get_raid_superblock_overhead(device_size))
            == raid.get_size()
        )

    def test_add_partition_from_another_node_to_array_fails(self):
        node = factory.make_Node()
        other_node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(10)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_5,
            uuid=uuid,
            block_devices=block_devices,
        )
        partition = factory.make_PartitionTable(
            block_device=factory.make_PhysicalBlockDevice(
                node=other_node, size=device_size
            )
        ).add_partition()
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "['Partition must be on a device from the same node as "
                "the rest of the array.']"
            ),
        ):
            raid.add_partition(partition, FILESYSTEM_TYPE.RAID)
        assert 10 == raid.filesystems.count()  # Nothing added
        assert (
            9 * (device_size - get_raid_superblock_overhead(device_size))
            == raid.get_size()
        )

    def test_add_already_used_device_to_array_fails(self):
        node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(10)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_5,
            uuid=uuid,
            block_devices=block_devices,
        )
        device = factory.make_PhysicalBlockDevice(node=node, size=device_size)
        Filesystem.objects.create(
            node_config=node.current_config,
            block_device=device,
            mount_point="/export/home",
            fstype=FILESYSTEM_TYPE.EXT4,
        )
        with pytest.raises(
            ValidationError,
            match=re.escape("['There is another filesystem on this device.']"),
        ):
            raid.add_device(device, FILESYSTEM_TYPE.RAID)
        assert 10 == raid.filesystems.count()  # Nothing added.
        assert (
            9 * (device_size - get_raid_superblock_overhead(device_size))
            == raid.get_size()
        )

    def test_remove_device_from_array_invalidates_array_fails(self):
        """Checks it's not possible to remove a device from an RAID in such way
        as to make the RAID invalid (a 1-device RAID-0/1, a 2-device RAID-5
        etc). The goal is to make sure we trigger the RAID internal validation.
        """
        node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(4)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_6,
            uuid=uuid,
            block_devices=block_devices,
        )
        fsids_before = [fs.id for fs in raid.filesystems.all()]
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 6 must have at least 4 raid "
                "devices and any number of spares.']}"
            ),
        ):
            raid.remove_device(block_devices[0])
        assert 4 == raid.filesystems.count()
        assert (
            2 * (device_size - get_raid_superblock_overhead(device_size))
            == raid.get_size()
        )
        # Ensure the filesystems are the exact same before and after.
        assert sorted(fsids_before, key=str) == sorted(
            [fs.id for fs in raid.filesystems.all()], key=str
        )

    def test_remove_partition_from_array_invalidates_array_fails(self):
        """Checks it's not possible to remove a partition from an RAID in such
        way as to make the RAID invalid (a 1-device RAID-0/1, a 2-device RAID-5
        etc). The goal is to make sure we trigger the RAID internal validation.
        """
        node = factory.make_Node(bios_boot_method="uefi")
        device_size = 10 * 1000**4
        partitions = [
            factory.make_PartitionTable(
                table_type=PARTITION_TABLE_TYPE.GPT,
                block_device=factory.make_PhysicalBlockDevice(
                    node=node, size=device_size
                ),
            ).add_partition()
            for _ in range(4)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_6,
            uuid=uuid,
            partitions=partitions,
        )
        fsids_before = [fs.id for fs in raid.filesystems.all()]
        with pytest.raises(
            ValidationError,
            match=re.escape(
                "{'__all__': ['RAID level 6 must have at least 4 raid "
                "devices and any number of spares.']}"
            ),
        ):
            raid.remove_partition(partitions[0])
        assert 4 == raid.filesystems.count()
        assert (
            2
            * (
                partitions[0].size
                - get_raid_superblock_overhead(partitions[0].size)
            )
            == raid.get_size()
        )
        # Ensure the filesystems are the exact same before and after.
        assert sorted(fsids_before, key=str) == sorted(
            [fs.id for fs in raid.filesystems.all()], key=str
        )

    def test_remove_device_from_array(self):
        node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(10)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_5,
            uuid=uuid,
            block_devices=block_devices[:-2],
            spare_devices=block_devices[-2:],
        )
        raid.remove_device(block_devices[0])
        assert 9 == raid.filesystems.count()
        assert (
            6 * (device_size - get_raid_superblock_overhead(device_size))
            == raid.get_size()
        )

    def test_remove_partition_from_array(self):
        node = factory.make_Node()
        device_size = 10 * 1000**4
        partitions = [
            factory.make_PartitionTable(
                block_device=factory.make_PhysicalBlockDevice(
                    node=node, size=device_size
                )
            ).add_partition()
            for _ in range(10)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_5,
            uuid=uuid,
            partitions=partitions[:-2],
            spare_partitions=partitions[-2:],
        )
        raid.remove_partition(partitions[0])
        assert 9 == raid.filesystems.count()
        assert (
            6
            * (
                partitions[0].size
                - get_raid_superblock_overhead(partitions[0].size)
            )
            == raid.get_size()
        )

    def test_remove_invalid_partition_from_array_fails(self):
        node = factory.make_Node(bios_boot_method="uefi")
        device_size = 10 * 1000**4
        partitions = [
            factory.make_PartitionTable(
                table_type=PARTITION_TABLE_TYPE.GPT,
                block_device=factory.make_PhysicalBlockDevice(
                    node=node, size=device_size
                ),
            ).add_partition()
            for _ in range(10)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_5,
            uuid=uuid,
            partitions=partitions,
        )
        with pytest.raises(
            ValidationError,
            match=re.escape("['Partition does not belong to this array.']"),
        ):
            raid.remove_partition(
                factory.make_PartitionTable(
                    block_device=factory.make_PhysicalBlockDevice(
                        node=node, size=device_size
                    )
                ).add_partition()
            )
        assert 10 == raid.filesystems.count()
        assert (
            9
            * (
                partitions[0].size
                - get_raid_superblock_overhead(partitions[0].size)
            )
            == raid.get_size()
        )

    def test_remove_device_from_array_fails(self):
        node = factory.make_Node()
        device_size = 10 * 1000**4
        block_devices = [
            factory.make_PhysicalBlockDevice(node=node, size=device_size)
            for _ in range(10)
        ]
        uuid = str(uuid4())
        raid = RAID.objects.create_raid(
            name="md0",
            level=FILESYSTEM_GROUP_TYPE.RAID_5,
            uuid=uuid,
            block_devices=block_devices,
        )
        with pytest.raises(
            ValidationError,
            match=re.escape("['Device does not belong to this array.']"),
        ):
            raid.remove_device(
                factory.make_PhysicalBlockDevice(node=node, size=device_size)
            )
        assert 10 == raid.filesystems.count()
        assert (
            9 * (device_size - get_raid_superblock_overhead(device_size))
            == raid.get_size()
        )


@pytest.mark.usefixtures("maasdb", "mock_openfga")
class TestBcache:
    def test_objects_is_BcacheManager(self):
        assert isinstance(Bcache.objects, BcacheManager)

    def test_group_type_set_to_BCACHE(self):
        obj = Bcache()
        assert FILESYSTEM_GROUP_TYPE.BCACHE == obj.group_type

    def test_create_bcache_with_physical_block_devices(self):
        """Checks creation of a Bcache with physical block devices for caching
        and backing roles."""
        node = factory.make_Node()
        backing_size = 10 * 1000**4
        cache_set = factory.make_CacheSet(node=node)
        backing_device = factory.make_PhysicalBlockDevice(
            node=node, size=backing_size
        )
        uuid = str(uuid4())
        bcache = Bcache.objects.create_bcache(
            name="bcache0",
            uuid=uuid,
            cache_set=cache_set,
            backing_device=backing_device,
            cache_mode=CACHE_MODE_TYPE.WRITEBACK,
        )

        # Verify the filesystems were properly created on the target devices
        assert backing_size == bcache.get_size()
        assert (
            FILESYSTEM_TYPE.BCACHE_BACKING
            == backing_device.get_effective_filesystem().fstype
        )
        assert cache_set == bcache.cache_set
        assert (
            bcache
            == backing_device.get_effective_filesystem().filesystem_group
        )

    def test_create_bcache_with_virtual_block_devices(self):
        """Checks creation of a Bcache with virtual block devices for caching
        and backing roles."""
        factory.make_Node()
        node = factory.make_Node()
        backing_size = 10 * 1000**4
        cache_size = 1000**4
        # A caching device that's ridiculously fast to read from, but slow for
        # writing to it.
        cache_device = RAID.objects.create_raid(
            block_devices=[
                factory.make_PhysicalBlockDevice(node=node, size=cache_size)
                for _ in range(10)
            ],
            level=FILESYSTEM_GROUP_TYPE.RAID_1,
        ).virtual_device
        cache_set = factory.make_CacheSet(block_device=cache_device)
        # A ridiculously reliable backing store.
        backing_device = RAID.objects.create_raid(
            block_devices=[
                factory.make_PhysicalBlockDevice(node=node, size=backing_size)
                for _ in range(12)
            ],  # 10 data devices, 2 checksum devices.
            level=FILESYSTEM_GROUP_TYPE.RAID_6,
        ).virtual_device

        bcache = Bcache.objects.create_bcache(
            cache_set=cache_set,
            backing_device=backing_device,
            cache_mode=CACHE_MODE_TYPE.WRITEAROUND,
        )

        # Verify the filesystems were properly created on the target devices
        assert (
            10 * (backing_size - get_raid_superblock_overhead(backing_size))
            == bcache.get_size()
        )
        assert (
            FILESYSTEM_TYPE.BCACHE_CACHE
            == cache_device.get_effective_filesystem().fstype
        )
        assert (
            FILESYSTEM_TYPE.BCACHE_BACKING
            == backing_device.get_effective_filesystem().fstype
        )
        assert cache_set == bcache.cache_set
        assert (
            bcache
            == backing_device.get_effective_filesystem().filesystem_group
        )
        assert "md0" == cache_device.name
        assert "md1" == backing_device.name

    def test_create_bcache_auto_name_with_multiple_nodes(self):
        node_a = factory.make_Node()
        node_b = factory.make_Node()
        # Pre-occupy bcache0 on node_b — a buggy implementation would pick
        # this up and incorrectly skip to bcache1 for node_a's first Bcache.
        Bcache.objects.create_bcache(
            cache_set=factory.make_CacheSet(node=node_b),
            backing_device=factory.make_PhysicalBlockDevice(node=node_b),
            cache_mode=CACHE_MODE_TYPE.WRITEBACK,
        )
        bcache0 = Bcache.objects.create_bcache(
            cache_set=factory.make_CacheSet(node=node_a),
            backing_device=factory.make_PhysicalBlockDevice(node=node_a),
            cache_mode=CACHE_MODE_TYPE.WRITEBACK,
        )
        assert "bcache0" == bcache0.virtual_device.name
        bcache1 = Bcache.objects.create_bcache(
            cache_set=factory.make_CacheSet(node=node_a),
            backing_device=factory.make_PhysicalBlockDevice(node=node_a),
            cache_mode=CACHE_MODE_TYPE.WRITEBACK,
        )
        assert "bcache1" == bcache1.virtual_device.name

    def test_create_bcache_with_partitions(self):
        """Checks creation of a Bcache with partitions for caching and backing
        roles."""
        node = factory.make_Node()
        backing_size = 10 * 1000**4
        cache_size = 1000**4
        cache_partition = factory.make_PartitionTable(
            block_device=factory.make_PhysicalBlockDevice(
                node=node, size=cache_size
            )
        ).add_partition()
        cache_set = factory.make_CacheSet(partition=cache_partition)
        backing_partition = factory.make_PartitionTable(
            block_device=factory.make_PhysicalBlockDevice(
                node=node, size=backing_size
            )
        ).add_partition()
        uuid = str(uuid4())
        bcache = Bcache.objects.create_bcache(
            name="bcache0",
            uuid=uuid,
            cache_set=cache_set,
            backing_partition=backing_partition,
            cache_mode=CACHE_MODE_TYPE.WRITEBACK,
        )

        # Verify the filesystems were properly created on the target devices
        assert backing_partition.size == bcache.get_size()
        assert (
            FILESYSTEM_TYPE.BCACHE_CACHE
            == cache_partition.get_effective_filesystem().fstype
        )
        assert (
            FILESYSTEM_TYPE.BCACHE_BACKING
            == backing_partition.get_effective_filesystem().fstype
        )
        assert cache_set == bcache.cache_set
        assert (
            bcache
            == backing_partition.get_effective_filesystem().filesystem_group
        )

    def test_create_bcache_with_block_devices_and_partition(self):
        """Checks creation of a Bcache with a partition for caching and a
        physical block device for backing."""
        node = factory.make_Node()
        backing_size = 10 * 1000**4
        cache_size = 1000**4
        cache_partition = factory.make_PartitionTable(
            block_device=factory.make_PhysicalBlockDevice(
                node=node, size=cache_size
            )
        ).add_partition()
        cache_set = factory.make_CacheSet(partition=cache_partition)
        backing_device = factory.make_PhysicalBlockDevice(
            node=node, size=backing_size
        )
        uuid = str(uuid4())
        bcache = Bcache.objects.create_bcache(
            name="bcache0",
            uuid=uuid,
            cache_set=cache_set,
            backing_device=backing_device,
            cache_mode=CACHE_MODE_TYPE.WRITEBACK,
        )

        # Verify the filesystems were properly created on the target devices
        assert backing_size == bcache.get_size()
        assert (
            FILESYSTEM_TYPE.BCACHE_CACHE
            == cache_partition.get_effective_filesystem().fstype
        )
        assert (
            FILESYSTEM_TYPE.BCACHE_BACKING
            == backing_device.get_effective_filesystem().fstype
        )
        assert cache_set == bcache.cache_set
        assert (
            bcache
            == backing_device.get_effective_filesystem().filesystem_group
        )

    def test_delete_bcache(self):
        """Ensures deletion of a bcache also deletes bcache filesystems from
        caching and backing devices."""
        node = factory.make_Node()
        backing_size = 10 * 1000**4
        cache_set = factory.make_CacheSet(node=node)
        backing_device = factory.make_PhysicalBlockDevice(
            node=node, size=backing_size
        )
        bcache = Bcache.objects.create_bcache(
            cache_set=cache_set,
            backing_device=backing_device,
            cache_mode=CACHE_MODE_TYPE.WRITEBACK,
        )
        bcache.delete()

        # Verify both filesystems were deleted.
        assert backing_device.get_effective_filesystem() is None
        # Verify the cache_set is not deleted.
        assert reload_object(cache_set) is not None
