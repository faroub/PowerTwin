"""Tests for the CIL protocol gateway's lifecycle and its safety boundary.

The Modbus TCP gateway is a **standalone** component: it is a library that an
operator or a test starts on purpose, and the application itself never does.
These tests state the properties that make that claim true and that keep it
true:

* the application never constructs the gateway and never starts its listener,
  so the normal lifecycle opens no command-accepting socket at all,
* the shipped defaults leave the listener disabled, the write path disabled
  and the bind address on the loopback interface,
* an operator who explicitly enables the gateway gets a loopback listener and
  nothing more — opening the listener and allowing writes are two separate
  enablements,
* every command that reaches the gateway is validated and audited, whether it
  is accepted or refused.

The properties are asserted on behaviour rather than on source: the lifecycle
test observes the application from outside and records every start attempt it
makes, and the listener tests open a real loopback socket.
"""

from __future__ import annotations

import socket
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.communication.gateway_service import ProtocolGatewayService
from backend.app.communication.modbus_server import ModbusTCPGatewayServer
from backend.app.controllers.command_log import CommandStatus, ControlCommandLog
from backend.app.core.config import Settings, settings
from backend.app.main import app

#: Register addresses of the documented command map.
REG_COMMAND_ACTIVE_POWER_W = 100
REG_WATCHDOG_HEARTBEAT_COUNTER = 104


def _free_port() -> int:
    """Return a currently free loopback TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


# =============================================================================
# The application lifecycle never starts the gateway
# =============================================================================


def test_the_application_lifecycle_never_starts_the_protocol_gateway(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The application must never construct or start the CIL gateway.

    If the application lifecycle started the gateway, the platform would open
    a command-accepting socket that no operator asked for — the very thing
    the safety rules forbid. The test observes the application from outside
    and records every construction and every start attempt, so a gateway that
    is wired into the start-up path fails the test rather than passing it.
    """
    constructed: list[ProtocolGatewayService] = []
    started: list[ModbusTCPGatewayServer] = []

    original_init = ProtocolGatewayService.__init__
    original_start = ModbusTCPGatewayServer.start

    def _recording_init(self: ProtocolGatewayService, *args: Any, **kwargs: Any) -> None:
        """Record the construction before delegating to the original."""
        constructed.append(self)
        original_init(self, *args, **kwargs)

    def _recording_start(self: ModbusTCPGatewayServer) -> bool:
        """Record the start attempt before delegating to the original."""
        started.append(self)
        return original_start(self)

    monkeypatch.setattr(ProtocolGatewayService, "__init__", _recording_init)
    monkeypatch.setattr(ModbusTCPGatewayServer, "start", _recording_start)

    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200, response.text

    assert not constructed, (
        "the application constructed the protocol gateway; the gateway is a "
        "standalone component that the application must never build"
    )
    assert not started, (
        "the application started the protocol gateway listener; the platform "
        "must not open a command-accepting socket on its own"
    )


def test_the_gateway_is_disabled_by_the_shipped_defaults() -> None:
    """The shipped defaults leave the gateway and its write path off.

    The contract is about the values the platform ships with, not about the
    values of the machine the test happens to run on: a developer machine may
    carry its own `.env`, and the defaults are read from the settings model
    rather than from the environment.
    """
    fields = Settings.model_fields

    assert fields["PROTOCOL_GATEWAY_ENABLED"].default is False, (
        "the gateway must be disabled by default"
    )
    assert fields["ALLOW_EXTERNAL_MODBUS_WRITES"].default is False, (
        "the external controller write path must be disabled by default"
    )
    assert fields["PROTOCOL_GATEWAY_HOST"].default == "127.0.0.1", (
        "the gateway must bind the loopback interface by default"
    )


def test_the_default_configuration_opens_no_socket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A gateway built under the shipped defaults opens no socket.

    The listener is refused before any socket is created, so the port stays
    free and a connection to it is refused.
    """
    monkeypatch.setattr(settings, "PROTOCOL_GATEWAY_ENABLED", False)
    port = _free_port()

    server = ModbusTCPGatewayServer(host="127.0.0.1", port=port)
    assert server.enabled is False

    assert server.start() is False
    assert server.is_running is False

    with (
        pytest.raises(OSError),
        socket.create_connection(("127.0.0.1", port), timeout=1),
    ):
        pass


# =============================================================================
# Explicit configuration opens a loopback listener — and nothing more
# =============================================================================


def test_an_explicitly_enabled_gateway_opens_a_loopback_listener(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An operator who enables the gateway gets a loopback listener.

    The explicit enablement is the only thing that opens the socket, and the
    socket is still bound to the loopback interface.
    """
    monkeypatch.setattr(settings, "PROTOCOL_GATEWAY_ENABLED", True)
    port = _free_port()

    server = ModbusTCPGatewayServer(host="127.0.0.1", port=port)
    assert server.enabled is True
    assert server.start() is True
    try:
        assert server.is_running is True
        with socket.create_connection(("127.0.0.1", port), timeout=3) as probe:
            assert probe.getpeername()[0] == "127.0.0.1"
    finally:
        server.stop()
    assert server.is_running is False


def test_an_explicitly_enabled_gateway_still_refuses_a_non_loopback_bind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enabling the gateway does not enable a non-loopback bind.

    The enablement opens the listener; it does not widen the network scope.
    A gateway that is enabled and pointed at an address outside the loopback
    interface refuses to start, and opens no socket.
    """
    monkeypatch.setattr(settings, "PROTOCOL_GATEWAY_ENABLED", True)
    port = _free_port()

    server = ModbusTCPGatewayServer(host="192.168.1.100", port=port)
    assert server.enabled is True

    assert server.start() is False
    assert server.is_running is False


def test_the_external_write_path_stays_refused_while_writes_are_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Opening the listener does not open the write path.

    The two enablements are independent. A gateway whose listener is open
    still refuses every write, and the refusal is recorded in the audit
    trail — an accepted command can never be a silent one.
    """
    monkeypatch.setattr(settings, "PROTOCOL_GATEWAY_ENABLED", True)
    monkeypatch.setattr(settings, "ALLOW_EXTERNAL_MODBUS_WRITES", False)

    audit_log = ControlCommandLog()
    gateway = ProtocolGatewayService(audit_log=audit_log)
    assert gateway.modbus_server.enabled is True
    assert gateway.modbus_server.allow_writes is False

    accepted, reason = gateway.process_external_command(
        requestor="CIL_PPC",
        target_equipment_id="PPC_01",
        address=REG_COMMAND_ACTIVE_POWER_W,
        value=5_000_000.0,
        current_time_ns=1_000_000_000,
    )

    assert accepted is False
    assert "REJECTED_WRITES_DISABLED" in reason

    entry = audit_log.entries[-1]
    assert entry.status == CommandStatus.REJECTED_INTERLOCK
    assert "REJECTED_WRITES_DISABLED" in entry.reason
    assert entry.source_layer == "EXTERNAL_CIL:CIL_PPC"
    assert entry.action_name == "WRITE_REGISTER:COMMAND_ACTIVE_POWER_W"


def test_an_explicitly_configured_gateway_validates_and_audits_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With both enablements given, the gateway validates and audits every command.

    An accepted setpoint is recorded as accepted. A setpoint outside the
    documented range and a heartbeat that does not advance are refused, and
    both refusals are recorded with the reason they were refused for.
    """
    monkeypatch.setattr(settings, "PROTOCOL_GATEWAY_ENABLED", True)
    monkeypatch.setattr(settings, "ALLOW_EXTERNAL_MODBUS_WRITES", True)

    audit_log = ControlCommandLog()
    gateway = ProtocolGatewayService(audit_log=audit_log)

    accepted, _ = gateway.process_external_command(
        requestor="CIL_PPC",
        target_equipment_id="PPC_01",
        address=REG_COMMAND_ACTIVE_POWER_W,
        value=1_000_000.0,
        current_time_ns=1_000_000_000,
    )
    assert accepted is True
    assert audit_log.entries[-1].status == CommandStatus.ACCEPTED

    refused, reason = gateway.process_external_command(
        requestor="CIL_PPC",
        target_equipment_id="PPC_01",
        address=REG_COMMAND_ACTIVE_POWER_W,
        value=100_000_000.0,
        current_time_ns=2_000_000_000,
    )
    assert refused is False
    assert "REJECTED_OUT_OF_RANGE" in reason
    assert audit_log.entries[-1].status == CommandStatus.REJECTED_INTERLOCK
    assert "REJECTED_OUT_OF_RANGE" in audit_log.entries[-1].reason

    heartbeat, _ = gateway.process_external_command(
        requestor="CIL_PPC",
        target_equipment_id="PPC_01",
        address=REG_WATCHDOG_HEARTBEAT_COUNTER,
        value=1.0,
        current_time_ns=3_000_000_000,
    )
    assert heartbeat is True

    stale, stale_reason = gateway.process_external_command(
        requestor="CIL_PPC",
        target_equipment_id="PPC_01",
        address=REG_WATCHDOG_HEARTBEAT_COUNTER,
        value=1.0,
        current_time_ns=4_000_000_000,
    )
    assert stale is False
    assert "REJECTED_STALE_HEARTBEAT" in stale_reason
    assert audit_log.entries[-1].status == CommandStatus.REJECTED_INTERLOCK
    assert "REJECTED_STALE_HEARTBEAT" in audit_log.entries[-1].reason


def test_a_write_that_cannot_be_decoded_is_still_audited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refusal that happens before the command is decoded is recorded too.

    A write to an undocumented address never reaches the semantic validation
    path. It is recorded anyway, so that no attempt is invisible in the trail.
    """
    monkeypatch.setattr(settings, "PROTOCOL_GATEWAY_ENABLED", True)
    monkeypatch.setattr(settings, "ALLOW_EXTERNAL_MODBUS_WRITES", True)

    audit_log = ControlCommandLog()
    gateway = ProtocolGatewayService(audit_log=audit_log)

    gateway.audit_rejected_write(
        address=999,
        reason="REJECTED_INVALID_ADDRESS: Modbus address 0x03E7 not found in map.",
        client_id="CIL_PPC",
    )

    entry = audit_log.entries[-1]
    assert entry.status == CommandStatus.REJECTED_INTERLOCK
    assert "REJECTED_INVALID_ADDRESS" in entry.reason
    assert entry.source_layer == "EXTERNAL_CIL:CIL_PPC"
