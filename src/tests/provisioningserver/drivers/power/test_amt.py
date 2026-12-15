# Copyright 2015-2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).


from os.path import dirname, join
from pathlib import Path
from random import choice
from textwrap import dedent
from unittest.mock import call, sentinel

from lxml import etree
import pytest

from maastesting.factory import factory
from provisioningserver.drivers.power import amt as amt_module
from provisioningserver.drivers.power import (
    PowerActionError,
    PowerAuthError,
    PowerConnError,
    PowerFatalError,
)
from provisioningserver.drivers.power.amt import (
    AMT_DEFAULT_PORT,
    AMT_DEFAULT_USER,
    AMT_ERRORS,
    AMT_HTTP_PORT,
    AMT_HTTPS_PORT,
    AMTPowerDriver,
)
from provisioningserver.utils.shell import ProcessResult
from provisioningserver.utils.snap import SnapPaths

AMTTOOL_OUTPUT = dedent(
    """\
### AMT info on machine '192.168.0.10' ###
AMT version:  %s
Hostname:     maas.is.the.best
Powerstate:   %s
Remote Control Capabilities:
    IanaOemNumber                   0
    OemDefinedCapabilities          IDER SOL BiosSetup
    SpecialCommandsSupported        PXE-boot HD-boot cd-boot
    SystemCapabilitiesSupported     powercycle powerdown powerup reset
    SystemFirmwareCapabilities      0
"""
).encode("utf-8")


WSMAN_IDENTIFY_OUTPUT = dedent(
    """\
  <a:Header/>
  <a:Body>
    <b:IdentifyResponse>
      <b:ProtocolVersion>http://schemas.dmtf.org/wbem/wsman/1/wsman.xsd</b:ProtocolVersion>
      <b:ProductVendor>Intel(r)</b:ProductVendor>
      <b:ProductVersion>AMT %s</b:ProductVersion>
      <c:DASHVersion>1.0.0</c:DASHVersion>
      <b:SecurityProfiles>
        ...
"""
).encode("utf-8")


WSMAN_OUTPUT = dedent(
    """\
...
  <a:Body>
    <g:PullResponse>
      <g:Items>
        <h:CIM_AssociatedPowerManagementService>
          <h:AvailableRequestedPowerStates>2</h:AvailableRequestedPowerStates>
          <h:PowerState>%s</h:PowerState>
          <h:RequestedPowerState>2</h:RequestedPowerState>
          <h:ServiceProvided>
          ...
"""
).encode("utf-8")


def make_context():
    return {
        "system_id": factory.make_name("system_id"),
        "power_address": factory.make_name("power_address"),
        "ip_address": factory.make_ipv4_address(),
        "power_user": factory.make_name("power_user"),
        "power_pass": factory.make_name("power_pass"),
        "port": factory.pick_port(),
        "allow_legacy_renegotiation": "true",
    }


class TestAMTPowerDriver:
    @pytest.fixture(autouse=True)
    def _setup(self, mocker):
        self.mocker = mocker
        self.mocker.patch.object(amt_module, "sleep")

    def _expected_connection_args(
        self, ip_address, power_user, power_pass, port
    ):
        args = (
            "--hostname",
            ip_address,
            "--port",
            str(port),
            "--username",
            power_user,
            "--password",
            power_pass,
            "--noverifypeer",
            "--noverifyhost",
            "--non-interactive",
        )
        if str(port) == AMT_HTTPS_PORT:
            args += ("--cacert", "/etc/ssl/certs/ca-certificates.crt")
        return args

    def test_get_wsman_connection_args_passes_special_chars_verbatim(self):
        amt_power_driver = AMTPowerDriver()
        args = amt_power_driver._get_wsman_connection_args(
            "192.168.1.10", "admin", "p@ss:w/rd!", AMT_HTTP_PORT
        )
        assert args == (
            "--hostname",
            "192.168.1.10",
            "--port",
            AMT_HTTP_PORT,
            "--username",
            "admin",
            "--password",
            "p@ss:w/rd!",
            "--noverifypeer",
            "--noverifyhost",
            "--non-interactive",
        )

    def test_get_wsman_connection_args_forces_https_with_cacert(self):
        amt_power_driver = AMTPowerDriver()
        args = amt_power_driver._get_wsman_connection_args(
            "192.168.1.10", "admin", "p@ss", AMT_HTTPS_PORT
        )
        assert args[-2:] == ("--cacert", "/etc/ssl/certs/ca-certificates.crt")

    def patch_run_command(
        self, stdout=b"", stderr=b"", returncode=0, decode=False
    ):
        mock_run_command = self.mocker.patch.object(
            amt_module.shell, "run_command"
        )
        if decode:
            stdout = stdout.decode()
            stderr = stderr.decode()
        mock_run_command.return_value = ProcessResult(
            stdout=stdout, stderr=stderr, returncode=returncode
        )
        return mock_run_command

    def test_missing_packages(self, mocker):
        mocker.patch.object(
            amt_module.shell, "has_command_available", return_value=False
        )
        driver = amt_module.AMTPowerDriver()
        missing = driver.detect_missing_packages()
        assert ["wsmancli"] == missing

    def test_no_missing_packages(self, mocker):
        mocker.patch.object(
            amt_module.shell, "has_command_available", return_value=True
        )
        driver = amt_module.AMTPowerDriver()
        missing = driver.detect_missing_packages()
        assert [] == missing

    def test_render_wsman_state_xml_renders_xml(self):
        amt_power_driver = AMTPowerDriver()
        power_change = choice(["on", "off", "restart"])
        result = amt_power_driver._render_wsman_state_xml(power_change)

        with open(
            join(dirname(amt_module.__file__), "amt.wsman-state.xml"), "rb"
        ) as fd:
            tree = etree.fromstring(fd.read())
            power_states = {"on": "2", "off": "8", "restart": "10"}
            [state] = tree.xpath("//p:PowerState", namespaces=tree.nsmap)
            state.text = power_states[power_change]

            assert result == etree.tostring(tree)

    def test_get_power_state_gets_state(self):
        amt_power_driver = AMTPowerDriver()
        namespaces = {
            "h": (
                "http://schemas.dmtf.org/wbem/wscim/1/cim-schema"
                "/2/CIM_AssociatedPowerManagementService"
            )
        }
        xml = dedent(
            """\
            <?xml version="1.0" encoding="UTF-8"?>
            <root>text</root>
            <?xml version="1.0" encoding="UTF-8"?>
            <h:Envelope xmlns:h="%s">
                <h:Body>
                    <h:CIM_AssociatedPowerManagementService>
                        <h:PowerState>8</h:PowerState>
                    </h:CIM_AssociatedPowerManagementService>
                </h:Body>
            </h:Envelope>
        """
        ).encode("utf-8")

        result = amt_power_driver.get_power_state(
            xml % namespaces["h"].encode("utf-8")
        )

        assert result == "8"

    def test_run_runs_command(self, mocker):
        amt_power_driver = AMTPowerDriver()
        amt_power_driver.env = None
        command = (factory.make_name("command"),)
        power_pass = factory.make_name("power_pass")
        stdin = factory.make_name("stdin").encode("utf-8")
        run_command_mock = self.patch_run_command(stdout=b"stdout")

        result = amt_power_driver._run(command, power_pass, stdin)

        run_command_mock.assert_called_once_with(
            *command,
            stdin=stdin,
            extra_environ={"AMT_PASSWORD": power_pass},
            decode=False,
        )
        assert result == b"stdout"

    def test_run_sets_openssl_conf_when_legacy_renegotiation_allowed(
        self, mocker
    ):
        amt_power_driver = AMTPowerDriver()
        command = (factory.make_name("command"),)
        power_pass = factory.make_name("power_pass")
        run_command_mock = self.patch_run_command(stdout=b"stdout")

        amt_power_driver._run(
            command, power_pass, allow_legacy_renegotiation=True
        )

        run_command_mock.assert_called_once_with(
            *command,
            stdin=None,
            extra_environ={
                "AMT_PASSWORD": power_pass,
                "OPENSSL_CONF": amt_module.AMT_OPENSSL_CONF,
            },
            decode=False,
        )

    def test_run_raises_power_action_error(self, mocker):
        amt_power_driver = AMTPowerDriver()
        self.patch_run_command(returncode=1)
        with pytest.raises(PowerActionError):
            amt_power_driver._run(
                (),
                factory.make_name("power-pass"),
                None,
            )

    def test_run_raises_power_auth_error(self, mocker):
        amt_power_driver = AMTPowerDriver()
        self.patch_run_command(returncode=1, stderr=b"401 Unauthorized")
        with pytest.raises(PowerAuthError):
            amt_power_driver._run(
                (),
                factory.make_name("power-pass"),
                None,
            )

    def test_set_pxe_boot_sets_pxe(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        wsman_pxe_options = {
            "ChangeBootOrder": (
                join(dirname(amt_module.__file__), "amt.wsman-pxe.xml"),
                (
                    "http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/"
                    'CIM_BootConfigSetting?InstanceID="Intel(r) '
                    'AMT: Boot Configuration 0"'
                ),
            ),
            "SetBootConfigRole": (
                join(
                    dirname(amt_module.__file__), "amt.wsman-boot-config.xml"
                ),
                (
                    "http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/"
                    "CIM_BootService?SystemCreationClassName="
                    '"CIM_ComputerSystem"&SystemName="Intel(r) AMT"'
                    '&CreationClassName="CIM_BootService"&Name="Intel(r)'
                    ' AMT Boot Service"'
                ),
            ),
        }
        wsman_opts = (
            "-C",
            "/etc/openwsman/openwsman_client.conf",
            *self._expected_connection_args(
                ip_address, power_user, power_pass, port
            ),
            "--input",
            "-",
        )
        _run_mock = self.mocker.patch.object(amt_power_driver, "_run")
        amt_power_driver._set_pxe_boot(
            ip_address, power_user, power_pass, port
        )

        commands = []
        stdins = []
        for method, (schema_file, schema_uri) in wsman_pxe_options.items():
            with open(schema_file, "rb") as fd:
                action = ("invoke", "--method", method, schema_uri)
                command = ("wsman",) + wsman_opts + action
                commands.append(command)
                stdins.append(fd.read())
        _run_mock.assert_has_calls(
            [
                call(
                    commands[0],
                    power_pass,
                    stdin=stdins[0],
                    allow_legacy_renegotiation=False,
                ),
                call(
                    commands[1],
                    power_pass,
                    stdin=stdins[1],
                    allow_legacy_renegotiation=False,
                ),
            ]
        )

    def test_set_pxe_boot_logs_warning_and_continues_on_failure(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        _run_mock = self.mocker.patch.object(amt_power_driver, "_run")
        _run_mock.side_effect = PowerActionError()
        maaslog = self.mocker.patch.object(amt_module, "maaslog")

        amt_power_driver._set_pxe_boot(
            ip_address,
            factory.make_name("power_user"),
            factory.make_name("power_pass"),
            factory.pick_port(),
        )

        assert _run_mock.call_count == 2
        maaslog.warning.assert_called_with(
            f"Failed to change the boot order to PXE {ip_address}"
        )

    def test_issue_amttool_command_calls__run(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        port = factory.pick_port()
        power_pass = factory.make_name("power_pass")
        stdin = factory.make_name("stdin").encode("utf-8")
        cmd = choice(["power-cycle", "powerup"])
        command = "amttool", f"{ip_address}:{port}", cmd, "pxe"
        _run_mock = self.mocker.patch.object(amt_power_driver, "_run")
        _run_mock.return_value = b"output"

        result = amt_power_driver._issue_amttool_command(
            cmd,
            ip_address,
            power_pass,
            port,
            stdin=stdin,
        )

        _run_mock.assert_called_once_with(
            command, power_pass, stdin=stdin, allow_legacy_renegotiation=False
        )
        assert result == b"output"

    def test_issue_wsman_command_calls__run_for_power(self, mocker):
        amt_power_driver = AMTPowerDriver()
        power_change = choice(["on", "off", "restart"])
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        wsman_power_schema_uri = (
            "http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/"
            "CIM_PowerManagementService?SystemCreationClassName="
            '"CIM_ComputerSystem"&SystemName="Intel(r) AMT"'
            '&CreationClassName="CIM_PowerManagementService"&Name='
            '"Intel(r) AMT Power Management Service"'
        )
        command = (
            "wsman",
            "-C",
            "/etc/openwsman/openwsman_client.conf",
            *self._expected_connection_args(
                ip_address, power_user, power_pass, port
            ),
            "--input",
            "-",
            "invoke",
            "--method",
            "RequestPowerStateChange",
            wsman_power_schema_uri,
        )
        _render_wsman_state_xml_mock = self.mocker.patch.object(
            amt_power_driver, "_render_wsman_state_xml"
        )
        _render_wsman_state_xml_mock.return_value = b"stdin"
        _run_mock = self.mocker.patch.object(amt_power_driver, "_run")
        _run_mock.return_value = b"output"

        result = amt_power_driver._issue_wsman_command(
            power_change, ip_address, power_user, power_pass, port
        )

        _run_mock.assert_called_once_with(
            command,
            power_pass,
            stdin=b"stdin",
            allow_legacy_renegotiation=False,
        )
        assert result == b"output"

    def test_issue_wsman_command_calls__run_for_query(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        wsman_query_schema_uri = (
            "http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/"
            "CIM_AssociatedPowerManagementService"
        )
        wsman_opts = (
            "-C",
            "/etc/openwsman/openwsman_client.conf",
            *self._expected_connection_args(
                ip_address, power_user, power_pass, port
            ),
        )
        wsman_query_opts = wsman_opts + ("--optimize", "--encoding", "utf-8")
        action = ("enumerate", wsman_query_schema_uri)
        command = ("wsman",) + wsman_query_opts + action
        _run_mock = self.mocker.patch.object(amt_power_driver, "_run")
        _run_mock.return_value = b"ignored"

        amt_power_driver._issue_wsman_command(
            "query", ip_address, power_user, power_pass, port
        )

        _run_mock.assert_called_once_with(
            command, power_pass, stdin=None, allow_legacy_renegotiation=False
        )

    def test_issue_wsman_has_config_file_from_snap(self, mocker):
        self.mocker.patch.object(
            amt_module.snap.SnapPaths, "from_environ"
        ).return_value = SnapPaths(snap=Path("/snap/maas/current"))
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        amt_power_driver = AMTPowerDriver()
        _run_mock = self.mocker.patch.object(amt_power_driver, "_run")
        amt_power_driver._issue_wsman_command(
            "query", ip_address, power_user, power_pass, port
        )
        [call_] = _run_mock.mock_calls
        assert call_.args[0][:3] == (
            "wsman",
            "-C",
            "/snap/maas/current/etc/openwsman/openwsman_client.conf",
        )

    def test_amttool_query_state_queries_on(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        _issue_amttool_command_mock = self.mocker.patch.object(
            amt_power_driver, "_issue_amttool_command"
        )
        _issue_amttool_command_mock.return_value = AMTTOOL_OUTPUT % (
            b"",
            b"S0",
        )

        result = amt_power_driver.amttool_query_state(
            ip_address, power_user, power_pass, port
        )

        _issue_amttool_command_mock.assert_called_once_with(
            "info",
            ip_address,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )
        assert result == "on"

    def test_amttool_query_state_queries_off(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        _issue_amttool_command_mock = self.mocker.patch.object(
            amt_power_driver, "_issue_amttool_command"
        )
        _issue_amttool_command_mock.return_value = AMTTOOL_OUTPUT % (
            b"",
            b"S5 (soft-off)",
        )

        result = amt_power_driver.amttool_query_state(
            ip_address, power_user, power_pass, port
        )

        _issue_amttool_command_mock.assert_called_once_with(
            "info",
            ip_address,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )
        assert result == "off"

    def test_amttool_query_state_queries_unknown(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        amt_power_driver.ip_address = factory.make_name("ip_address")
        _issue_amttool_command_mock = self.mocker.patch.object(
            amt_power_driver, "_issue_amttool_command"
        )
        _issue_amttool_command_mock.return_value = AMTTOOL_OUTPUT % (
            b"",
            b"error",
        )

        with pytest.raises(PowerActionError):
            amt_power_driver.amttool_query_state(
                ip_address,
                power_user,
                power_pass,
                port,
            )
        _issue_amttool_command_mock.assert_called_once_with(
            "info",
            ip_address,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )

    def test_amttool_query_state_runs_query_loop(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        self.mocker.patch.object(
            amt_power_driver, "_issue_amttool_command"
        ).return_value = b""
        with pytest.raises(PowerActionError):
            amt_power_driver.amttool_query_state(
                ip_address,
                power_user,
                power_pass,
                port,
            )

    def test_amttool_restart_power_cycles(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        _issue_amttool_command_mock = self.mocker.patch.object(
            amt_power_driver, "_issue_amttool_command"
        )

        amt_power_driver.amttool_restart(
            ip_address, power_user, power_pass, port
        )

        _issue_amttool_command_mock.assert_called_once_with(
            "power_cycle",
            ip_address,
            power_pass,
            port,
            stdin=b"yes",
            allow_legacy_renegotiation=False,
        )

    def test_amttool_power_on_powers_on(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        _issue_amttool_command_mock = self.mocker.patch.object(
            amt_power_driver, "_issue_amttool_command"
        )
        amttool_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_query_state"
        )
        amttool_query_state_mock.return_value = "on"

        amt_power_driver.amttool_power_on(
            ip_address, power_user, power_pass, port
        )

        _issue_amttool_command_mock.assert_called_once_with(
            "powerup",
            ip_address,
            power_pass,
            port,
            stdin=b"yes",
            allow_legacy_renegotiation=False,
        )
        amttool_query_state_mock.assert_called_once_with(
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )

    def test_amttool_power_on_raises_power_action_error(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        self.mocker.patch.object(amt_power_driver, "_issue_amttool_command")
        amttool_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_query_state"
        )
        amttool_query_state_mock.return_value = "error"

        with pytest.raises(PowerActionError):
            amt_power_driver.amttool_power_on(
                ip_address,
                power_user,
                power_pass,
                port,
            )

    def test_amttool_power_off_powers_off(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        amttool_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_query_state"
        )
        amttool_query_state_mock.return_value = "off"

        amt_power_driver.amttool_power_off(
            ip_address, power_user, power_pass, port
        )

        amttool_query_state_mock.assert_called_once_with(
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )

    def test_amttool_power_off_raises_power_action_error(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        amttool_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_query_state"
        )
        amttool_query_state_mock.return_value = "error"
        self.mocker.patch.object(amt_power_driver, "_issue_amttool_command")

        with pytest.raises(PowerActionError):
            amt_power_driver.amttool_power_off(
                ip_address,
                power_user,
                power_pass,
                port,
            )

    def test_wsman_query_state_queries_on(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        get_power_state_mock = self.mocker.patch.object(
            amt_power_driver, "get_power_state"
        )
        get_power_state_mock.return_value = "2"
        _issue_wsman_command_mock = self.mocker.patch.object(
            amt_power_driver, "_issue_wsman_command"
        )
        _issue_wsman_command_mock.return_value = WSMAN_OUTPUT % b"2"

        result = amt_power_driver.wsman_query_state(
            ip_address, power_user, power_pass, port
        )

        _issue_wsman_command_mock.assert_called_once_with(
            "query",
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )
        assert result == "on"

    def test_wsman_query_state_queries_off(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        get_power_state_mock = self.mocker.patch.object(
            amt_power_driver, "get_power_state"
        )
        get_power_state_mock.return_value = "6"
        _issue_wsman_command_mock = self.mocker.patch.object(
            amt_power_driver, "_issue_wsman_command"
        )
        _issue_wsman_command_mock.return_value = WSMAN_OUTPUT % b"6"

        result = amt_power_driver.wsman_query_state(
            ip_address, power_user, power_pass, port
        )

        _issue_wsman_command_mock.assert_called_once_with(
            "query",
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )
        assert result == "off"

    def test_wsman_query_state_queries_unknown(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        get_power_state_mock = self.mocker.patch.object(
            amt_power_driver, "get_power_state"
        )
        get_power_state_mock.return_value = "unknown"
        _issue_wsman_command_mock = self.mocker.patch.object(
            amt_power_driver, "_issue_wsman_command"
        )
        _issue_wsman_command_mock.return_value = WSMAN_OUTPUT % b"error"

        with pytest.raises(PowerActionError):
            amt_power_driver.wsman_query_state(
                ip_address,
                power_user,
                power_pass,
                port,
            )
        _issue_wsman_command_mock.assert_called_once_with(
            "query",
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )

    def test_wsman_query_state_runs_query_loop(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        self.mocker.patch.object(
            amt_power_driver, "_issue_wsman_command"
        ).return_value = b""

        with pytest.raises(PowerActionError):
            amt_power_driver.wsman_query_state(
                ip_address,
                power_user,
                power_pass,
                port,
            )

    def test_wsman_power_on_powers_on(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        _set_pxe_boot_mock = self.mocker.patch.object(
            amt_power_driver, "_set_pxe_boot"
        )
        _issue_wsman_command_mock = self.mocker.patch.object(
            amt_power_driver, "_issue_wsman_command"
        )
        wsman_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "wsman_query_state"
        )
        wsman_query_state_mock.return_value = "on"

        amt_power_driver.wsman_power_on(
            ip_address, power_user, power_pass, port
        )

        _set_pxe_boot_mock.assert_called_once_with(
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )
        _issue_wsman_command_mock.assert_called_once_with(
            "on",
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )
        wsman_query_state_mock.assert_called_once_with(
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )

    def test_wsman_power_on_powers_restart(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        _set_pxe_boot_mock = self.mocker.patch.object(
            amt_power_driver, "_set_pxe_boot"
        )
        _issue_wsman_command_mock = self.mocker.patch.object(
            amt_power_driver, "_issue_wsman_command"
        )
        wsman_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "wsman_query_state"
        )
        wsman_query_state_mock.return_value = "on"

        amt_power_driver.wsman_power_on(
            ip_address, power_user, power_pass, port, restart=True
        )

        _set_pxe_boot_mock.assert_called_once_with(
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )
        _issue_wsman_command_mock.assert_called_once_with(
            "restart",
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )
        wsman_query_state_mock.assert_called_once_with(
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )

    def test_wsman_power_on_raises_power_action_error(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        self.mocker.patch.object(amt_power_driver, "_set_pxe_boot")
        self.mocker.patch.object(amt_power_driver, "_issue_wsman_command")
        wsman_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "wsman_query_state"
        )
        wsman_query_state_mock.return_value = "error"

        with pytest.raises(PowerActionError):
            amt_power_driver.wsman_power_on(
                ip_address,
                power_user,
                power_pass,
                port,
            )

    def test_wsman_power_on_powers_off(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        _issue_wsman_command_mock = self.mocker.patch.object(
            amt_power_driver, "_issue_wsman_command"
        )
        wsman_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "wsman_query_state"
        )
        wsman_query_state_mock.return_value = "off"

        amt_power_driver.wsman_power_off(
            ip_address, power_user, power_pass, port
        )

        _issue_wsman_command_mock.assert_called_once_with(
            "off",
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )
        wsman_query_state_mock.assert_called_once_with(
            ip_address,
            power_user,
            power_pass,
            port,
            allow_legacy_renegotiation=False,
        )

    def test_wsman_power_off_raises_power_action_error(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        self.mocker.patch.object(amt_power_driver, "_issue_wsman_command")
        wsman_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "wsman_query_state"
        )
        wsman_query_state_mock.return_value = "error"

        with pytest.raises(PowerActionError):
            amt_power_driver.wsman_power_off(
                ip_address,
                power_user,
                power_pass,
                port,
            )

    def test_get_amt_command_returns_amttool(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        mock_run_command = self.patch_run_command(
            stdout=WSMAN_IDENTIFY_OUTPUT % b"8.1.57",
            stderr=b"stderr",
            decode=True,
        )

        result = amt_power_driver._get_amt_command(
            ip_address, power_user, power_pass, port
        )
        mock_run_command.assert_called_once_with(
            "wsman",
            "-C",
            "/etc/openwsman/openwsman_client.conf",
            "identify",
            "--hostname",
            ip_address,
            "--port",
            str(port),
            "--username",
            power_user,
            "--password",
            power_pass,
            "--noverifypeer",
            "--noverifyhost",
            "--non-interactive",
            extra_environ={},
        )
        assert result == "amttool"

    def test_get_amt_command_returns_wsman(self, mocker):
        amt_power_driver = AMTPowerDriver()
        ip_address = factory.make_ipv4_address()
        power_user = factory.make_name("power_user")
        power_pass = factory.make_name("power_pass")
        port = factory.pick_port()
        mock_run_command = self.patch_run_command(
            stdout=WSMAN_IDENTIFY_OUTPUT % b"10.0.47",
            stderr=b"stderr",
            decode=True,
        )
        result = amt_power_driver._get_amt_command(
            ip_address, power_user, power_pass, port
        )

        mock_run_command.assert_called_once_with(
            "wsman",
            "-C",
            "/etc/openwsman/openwsman_client.conf",
            "identify",
            "--hostname",
            ip_address,
            "--port",
            str(port),
            "--username",
            power_user,
            "--password",
            power_pass,
            "--noverifypeer",
            "--noverifyhost",
            "--non-interactive",
            extra_environ={},
        )
        assert result == "wsman"

    def test_get_amt_command_sets_openssl_conf_when_legacy_allowed(
        self, mocker
    ):
        amt_power_driver = AMTPowerDriver()
        mock_run_command = self.patch_run_command(
            stdout=WSMAN_IDENTIFY_OUTPUT % b"10.0.47",
            decode=True,
        )

        amt_power_driver._get_amt_command(
            factory.make_ipv4_address(),
            factory.make_name("power_user"),
            factory.make_name("power_pass"),
            factory.pick_port(),
            allow_legacy_renegotiation=True,
        )

        assert mock_run_command.call_args.kwargs["extra_environ"] == {
            "OPENSSL_CONF": amt_module.AMT_OPENSSL_CONF,
        }

    def test_get_amt_command_crashes_when_amttool_has_no_output(self, mocker):
        amt_power_driver = AMTPowerDriver()
        self.patch_run_command(decode=True)
        with pytest.raises(PowerConnError):
            amt_power_driver._get_amt_command(
                sentinel.ip_address,
                sentinel.power_user,
                sentinel.power_pass,
                sentinel.port,
            )

    def test_get_amt_command_crashes_when_no_version_found(self, mocker):
        amt_power_driver = AMTPowerDriver()
        self.patch_run_command(stdout=b"No match here", decode=True)
        with pytest.raises(PowerActionError):
            amt_power_driver._get_amt_command(
                sentinel.ip_address,
                sentinel.power_user,
                sentinel.power_pass,
                sentinel.port,
            )

    def test_get_amt_command_raises_power_error(self, mocker):
        amt_power_driver = AMTPowerDriver()
        for error, error_info in AMT_ERRORS.items():
            self.patch_run_command(stderr=error.encode("utf-8"), decode=True)
            with pytest.raises(error_info.get("exception")):
                amt_power_driver._get_amt_command(
                    factory.make_ipv4_address(),
                    factory.make_name("power_user"),
                    factory.make_name("power_pass"),
                    factory.pick_port(),
                )

    def test_get_ip_address_returns_ip_address(self):
        amt_power_driver = AMTPowerDriver()
        power_address = factory.make_name("power_address")
        ip_address = factory.make_ipv4_address()
        result = amt_power_driver._get_ip_address(power_address, ip_address)
        assert result == ip_address

    def test_get_ip_address_returns_power_address(self):
        amt_power_driver = AMTPowerDriver()
        power_address = factory.make_name("power_address")
        result = amt_power_driver._get_ip_address(power_address, None)
        assert result == power_address

    def test_get_ip_address_raises_no_host_provided(self):
        amt_power_driver = AMTPowerDriver()
        with pytest.raises(PowerFatalError):
            amt_power_driver._get_ip_address(None, None)

    def test_power_on_without_user_port(self, mocker):
        # user and port were introduced in 3.6.
        amt_power_driver = AMTPowerDriver()
        context = make_context()
        context["power_user"] = None
        context["port"] = None
        del context["allow_legacy_renegotiation"]
        _get_amt_command_mock = self.mocker.patch.object(
            amt_power_driver, "_get_amt_command"
        )
        _get_amt_command_mock.return_value = "amttool"
        amttool_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_query_state"
        )
        amttool_query_state_mock.return_value = "on"
        amttool_restart_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_restart"
        )

        amt_power_driver.power_on(context["system_id"], context)

        _get_amt_command_mock.assert_called_once_with(
            context["ip_address"],
            AMT_DEFAULT_USER,
            context["power_pass"],
            AMT_DEFAULT_PORT,
            allow_legacy_renegotiation=False,
        )
        amttool_query_state_mock.assert_called_once_with(
            context["ip_address"],
            AMT_DEFAULT_USER,
            context["power_pass"],
            AMT_DEFAULT_PORT,
            allow_legacy_renegotiation=False,
        )
        amttool_restart_mock.assert_called_once_with(
            context["ip_address"],
            AMT_DEFAULT_USER,
            context["power_pass"],
            AMT_DEFAULT_PORT,
            allow_legacy_renegotiation=False,
        )

    def test_power_on_powers_on_with_amttool_when_already_on(self, mocker):
        amt_power_driver = AMTPowerDriver()
        context = make_context()
        _get_amt_command_mock = self.mocker.patch.object(
            amt_power_driver, "_get_amt_command"
        )
        _get_amt_command_mock.return_value = "amttool"
        amttool_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_query_state"
        )
        amttool_query_state_mock.return_value = "on"
        amttool_restart_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_restart"
        )

        amt_power_driver.power_on(context["system_id"], context)

        _get_amt_command_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        amttool_query_state_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        amttool_restart_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )

    def test_power_on_powers_on_with_amttool_when_already_off(self, mocker):
        amt_power_driver = AMTPowerDriver()
        context = make_context()
        _get_amt_command_mock = self.mocker.patch.object(
            amt_power_driver, "_get_amt_command"
        )
        _get_amt_command_mock.return_value = "amttool"
        amttool_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_query_state"
        )
        amttool_query_state_mock.return_value = "off"
        amttool_power_on_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_power_on"
        )

        amt_power_driver.power_on(context["system_id"], context)

        _get_amt_command_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        amttool_query_state_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        amttool_power_on_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )

    def test_power_on_powers_on_with_wsman_when_already_on(self, mocker):
        amt_power_driver = AMTPowerDriver()
        context = make_context()
        _get_amt_command_mock = self.mocker.patch.object(
            amt_power_driver, "_get_amt_command"
        )
        _get_amt_command_mock.return_value = "wsman"
        wsman_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "wsman_query_state"
        )
        wsman_query_state_mock.return_value = "on"
        wsman_power_on_mock = self.mocker.patch.object(
            amt_power_driver, "wsman_power_on"
        )

        amt_power_driver.power_on(context["system_id"], context)

        _get_amt_command_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        wsman_query_state_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        wsman_power_on_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            restart=True,
            allow_legacy_renegotiation=True,
        )

    def test_power_on_powers_on_with_wsman_when_already_off(self, mocker):
        amt_power_driver = AMTPowerDriver()
        context = make_context()
        _get_amt_command_mock = self.mocker.patch.object(
            amt_power_driver, "_get_amt_command"
        )
        _get_amt_command_mock.return_value = "wsman"
        wsman_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "wsman_query_state"
        )
        wsman_query_state_mock.return_value = "off"
        wsman_power_on_mock = self.mocker.patch.object(
            amt_power_driver, "wsman_power_on"
        )

        amt_power_driver.power_on(context["system_id"], context)

        _get_amt_command_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        wsman_query_state_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        wsman_power_on_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )

    def test_power_off_powers_off_with_amttool(self, mocker):
        amt_power_driver = AMTPowerDriver()
        context = make_context()
        _get_amt_command_mock = self.mocker.patch.object(
            amt_power_driver, "_get_amt_command"
        )
        _get_amt_command_mock.return_value = "amttool"
        amttool_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_query_state"
        )
        amttool_query_state_mock.return_value = "on"
        amttool_power_off_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_power_off"
        )

        amt_power_driver.power_off(context["system_id"], context)
        _get_amt_command_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        amttool_query_state_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        amttool_power_off_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )

    def test_power_off_powers_off_with_wsman(self, mocker):
        amt_power_driver = AMTPowerDriver()
        context = make_context()
        _get_amt_command_mock = self.mocker.patch.object(
            amt_power_driver, "_get_amt_command"
        )
        _get_amt_command_mock.return_value = "wsman"
        wsman_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "wsman_query_state"
        )
        wsman_query_state_mock.return_value = "on"
        wsman_power_off_mock = self.mocker.patch.object(
            amt_power_driver, "wsman_power_off"
        )

        amt_power_driver.power_off(context["system_id"], context)
        _get_amt_command_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        wsman_query_state_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        wsman_power_off_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )

    def test_power_query_queries_with_amttool(self, mocker):
        amt_power_driver = AMTPowerDriver()
        context = make_context()
        _get_amt_command_mock = self.mocker.patch.object(
            amt_power_driver, "_get_amt_command"
        )
        _get_amt_command_mock.return_value = "amttool"
        amttool_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "amttool_query_state"
        )
        amttool_query_state_mock.return_value = "off"

        state = amt_power_driver.power_query(context["system_id"], context)

        _get_amt_command_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        amttool_query_state_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        assert state == "off"

    def test_power_query_queries_with_wsman(self, mocker):
        amt_power_driver = AMTPowerDriver()
        context = make_context()
        _get_amt_command_mock = self.mocker.patch.object(
            amt_power_driver, "_get_amt_command"
        )
        _get_amt_command_mock.return_value = "wsman"
        wsman_query_state_mock = self.mocker.patch.object(
            amt_power_driver, "wsman_query_state"
        )
        wsman_query_state_mock.return_value = "on"

        state = amt_power_driver.power_query(context["system_id"], context)

        _get_amt_command_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        wsman_query_state_mock.assert_called_once_with(
            context["ip_address"],
            context["power_user"],
            context["power_pass"],
            context["port"],
            allow_legacy_renegotiation=True,
        )
        assert state == "on"
