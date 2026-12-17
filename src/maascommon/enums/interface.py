#  Copyright 2024 Canonical Ltd.  This software is licensed under the
#  GNU Affero General Public License version 3 (see the file LICENSE).

from enum import Enum, StrEnum


class BondMode(StrEnum):
    BALANCE_RR = "balance-rr"
    ACTIVE_BACKUP = "active-backup"
    BALANCE_XOR = "balance-xor"
    BROADCAST = "broadcast"
    LINK_AGGREGATION = "802.3ad"
    BALANCE_TLB = "balance-tlb"
    BALANCE_ALB = "balance-alb"


class BondLacpRate(StrEnum):
    SLOW = "slow"
    FAST = "fast"


class BondXmitHashPolicy(StrEnum):
    LAYER2 = "layer2"
    LAYER2_3 = "layer2+3"
    LAYER3_4 = "layer3+4"
    ENCAP2_3 = "encap2+3"
    ENCAP3_4 = "encap3+4"


class InterfaceType(str, Enum):
    """The vocabulary of possible types for `Interface`."""

    # Note: when these constants are changed, the custom SQL query
    # in StaticIPAddressManager.get_hostname_ip_mapping() must also
    # be changed.
    PHYSICAL = "physical"
    BOND = "bond"
    BRIDGE = "bridge"
    VLAN = "vlan"
    ALIAS = "alias"
    # Interface that is created when it is not linked to a node.
    UNKNOWN = "unknown"

    def __str__(self):
        return str(self.value)


class InterfaceLinkType(str, Enum):
    """The vocabulary of possible types to link a `Subnet` to a `Interface`."""

    AUTO = "auto"
    DHCP = "dhcp"
    STATIC = "static"
    LINK_UP = "link_up"

    def __str__(self):
        return str(self.value)
