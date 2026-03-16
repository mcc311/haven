"""Unit tests for protocol driver/monitor template rendering."""

import pytest

from haven.utils.protocol_driver_renderer import (
    ProtocolDriverRenderer,
    _detect_protocol,
)


@pytest.fixture
def wb_blueprint():
    """Wishbone-based design blueprint (e.g., CAN, UART)."""
    return {
        "module_name": "can_top",
        "clock": {"port": "clk_i"},
        "reset": {"name": "rst_i", "level": "high"},
        "io_specification": {
            "inputs": [
                {"name": "wb_adr_i", "width": 8, "direction": "input"},
                {"name": "wb_dat_i", "width": 8, "direction": "input"},
                {"name": "wb_we_i", "width": 1, "direction": "input"},
                {"name": "wb_cyc_i", "width": 1, "direction": "input"},
                {"name": "wb_stb_i", "width": 1, "direction": "input"},
                {"name": "wb_sel_i", "width": 1, "direction": "input"},
            ],
            "outputs": [
                {"name": "wb_dat_o", "width": 8, "direction": "output"},
                {"name": "wb_ack_o", "width": 1, "direction": "output"},
                {"name": "tx_o", "width": 1, "direction": "output"},
            ],
        },
        "protocol_flows": {
            "bus_field_mapping": {
                "addr": "wb_adr_i",
                "data": "wb_dat_i",
                "we": "wb_we_i",
                "read_data": "wb_dat_o",
                "sel": "wb_sel_i",
                "cyc": "wb_cyc_i",
                "stb": "wb_stb_i",
                "ack": "wb_ack_o",
            },
        },
    }


@pytest.fixture
def direct_blueprint():
    """Direct I/O design blueprint (e.g., ALU)."""
    return {
        "module_name": "alu",
        "clock": {"port": "clk"},
        "reset": {"name": "rst_n", "level": "low"},
        "io_specification": {
            "inputs": [
                {"name": "op", "width": 4, "direction": "input"},
                {"name": "a", "width": 32, "direction": "input"},
                {"name": "b", "width": 32, "direction": "input"},
            ],
            "outputs": [
                {"name": "result", "width": 32, "direction": "output"},
                {"name": "flags", "width": 4, "direction": "output"},
            ],
        },
    }


@pytest.fixture
def renderer():
    return ProtocolDriverRenderer()


class TestDetectProtocol:
    def test_wishbone(self, wb_blueprint):
        assert _detect_protocol(wb_blueprint) == "wishbone"

    def test_direct(self, direct_blueprint):
        assert _detect_protocol(direct_blueprint) == "direct"

    def test_no_protocol_flows(self):
        assert _detect_protocol({"module_name": "x"}) == "direct"


class TestCanRender:
    def test_driver(self, renderer, wb_blueprint):
        assert renderer.can_render(wb_blueprint, "driver")

    def test_monitor(self, renderer, wb_blueprint):
        assert renderer.can_render(wb_blueprint, "monitor")

    def test_seq_item_false(self, renderer, wb_blueprint):
        assert not renderer.can_render(wb_blueprint, "seq_item")


class TestWishboneDriver:
    def test_renders(self, renderer, wb_blueprint):
        code = renderer.render_driver(wb_blueprint)
        assert "class can_top_driver" in code
        assert "wb_write" in code
        assert "wb_read" in code
        assert "wb_cyc_i" in code
        assert "wb_stb_i" in code
        assert "wb_ack_o" in code
        assert "endclass" in code

    def test_wait_reset_high(self, renderer, wb_blueprint):
        code = renderer.render_driver(wb_blueprint)
        assert "== 1'b0" in code  # active-high reset: wait for 0

    def test_agent_name(self, renderer, wb_blueprint):
        code = renderer.render_driver(wb_blueprint, agent_name="wb")
        assert "class can_top_wb__driver" in code


class TestWishboneMonitor:
    def test_renders(self, renderer, wb_blueprint):
        code = renderer.render_monitor(wb_blueprint)
        assert "class can_top_monitor" in code
        assert "wb_stb_i" in code
        assert "wb_cyc_i" in code
        assert "wb_ack_o" in code
        assert "ap.write" in code
        assert "endclass" in code

    def test_samples_bus_fields(self, renderer, wb_blueprint):
        code = renderer.render_monitor(wb_blueprint)
        assert "txn.wb_adr_i" in code
        assert "txn.wb_dat_i" in code
        assert "txn.wb_we_i" in code
        assert "txn.wb_dat_o" in code

    def test_no_extra_signals(self, renderer, wb_blueprint):
        code = renderer.render_monitor(wb_blueprint)
        # Wishbone monitor only captures bus fields, not extra outputs
        assert "txn.tx_o" not in code


class TestDirectDriver:
    def test_renders(self, renderer, direct_blueprint):
        code = renderer.render_driver(direct_blueprint)
        assert "class alu_driver" in code
        assert "vif.op" in code
        assert "vif.a" in code
        assert "vif.b" in code
        assert "endclass" in code

    def test_wait_reset_low(self, renderer, direct_blueprint):
        code = renderer.render_driver(direct_blueprint)
        assert "== 1'b1" in code  # active-low reset: wait for 1


class TestDirectMonitor:
    def test_renders(self, renderer, direct_blueprint):
        code = renderer.render_monitor(direct_blueprint)
        assert "class alu_monitor" in code
        assert "txn.op" in code
        assert "txn.a" in code
        assert "txn.result" in code
        assert "txn.flags" in code
        assert "ap.write" in code
        assert "endclass" in code
