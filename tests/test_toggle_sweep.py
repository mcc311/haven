"""Tests for Phase 7 toggle sweep, config sweep, and FIFO stress sequences."""

from __future__ import annotations

import os
import re
from unittest.mock import patch

import pytest

# Set dummy API key before importing modules that init OpenAI clients
os.environ.setdefault("OPENAI_API_KEY", "sk-test-dummy")

from haven.phases.coverage_improver import CoverageImprover


@pytest.fixture
def improver() -> CoverageImprover:
    return CoverageImprover()


@pytest.fixture
def axi_state() -> dict:
    """Minimal AXI4-Lite state with register map (UE SPI-like)."""
    return {
        "task": {"module_name": "ue_spi"},
        "config": {},
        "iteration": 0,
        "protocol_flows": {
            "bus_field_mapping": {
                "we": "cfg_we",
                "awaddr": "cfg_awaddr_i",
                "wdata": "cfg_wdata_i",
                "araddr": "cfg_araddr_i",
                "wstrb": "cfg_wstrb_i",
            },
            "register_map": [
                {
                    "name": "CR",
                    "offset": 0x60,
                    "access": "rw",
                    "fields": [
                        {"name": "LOOP", "bits": "0", "access": "rw"},
                        {"name": "SPE", "bits": "1", "access": "rw"},
                        {"name": "MASTER", "bits": "2", "access": "rw"},
                        {"name": "CPOL", "bits": "3", "access": "rw"},
                        {"name": "CPHA", "bits": "4", "access": "rw"},
                        {"name": "LSB_FIRST", "bits": "9", "access": "rw"},
                    ],
                },
                {
                    "name": "SR",
                    "offset": 0x64,
                    "access": "ro",
                    "fields": [
                        {"name": "RX_EMPTY", "bits": "0", "access": "ro"},
                        {"name": "RX_FULL", "bits": "1", "access": "ro"},
                        {"name": "TX_EMPTY", "bits": "2", "access": "ro"},
                        {"name": "TX_FULL", "bits": "3", "access": "ro"},
                    ],
                },
                {
                    "name": "DTR",
                    "offset": 0x68,
                    "access": "wo",
                    "fields": [{"name": "TX_DATA", "bits": "7:0", "access": "wo"}],
                },
                {
                    "name": "DRR",
                    "offset": 0x6C,
                    "access": "ro",
                    "fields": [{"name": "RX_DATA", "bits": "7:0", "access": "ro"}],
                },
            ],
        },
    }


class TestToggleSweep:
    """Test _generate_toggle_sweep() walking-1/0 patterns."""

    def test_iter0_has_constant_and_walking(self, improver, axi_state):
        sv = improver._generate_toggle_sweep(axi_state)
        assert sv is not None
        assert "class seq_toggle_sweep" in sv
        # Constant patterns present on iter 0
        assert "32'hFFFF_FFFF" in sv
        assert "32'h5555_5555" in sv
        # Walking patterns present
        assert "(32'h1 << i)" in sv
        assert "~(32'h1 << i)" in sv
        # Read-back after walking
        assert "cfg_araddr_i" in sv

    def test_iter1_walking_only(self, improver, axi_state):
        axi_state["iteration"] = 1
        sv = improver._generate_toggle_sweep(axi_state)
        assert sv is not None
        assert "class seq_toggle_walk_1" in sv
        # No constant patterns on iter 1+
        assert "32'hFFFF_FFFF" not in sv
        # Walking patterns still present
        assert "(32'h1 << i)" in sv

    def test_addr_sweep_present(self, improver, axi_state):
        sv = improver._generate_toggle_sweep(axi_state)
        assert sv is not None
        assert "Address bus walking-1 sweep" in sv

    def test_syntactically_valid(self, improver, axi_state):
        sv = improver._generate_toggle_sweep(axi_state)
        assert sv is not None
        assert sv.count("class ") == 1
        assert sv.count("endclass") == 1
        assert sv.count("task body()") == 1
        assert sv.count("endtask") == 1

    def test_no_bus_mapping_returns_none(self, improver):
        state = {
            "task": {"module_name": "alu"},
            "config": {},
            "iteration": 0,
            "protocol_flows": {},
        }
        assert improver._generate_toggle_sweep(state) is None


class TestConfigSweep:
    """Test _generate_config_sweep() config-bit enumeration."""

    def test_generates_config_combinations(self, improver, axi_state):
        sv = improver._generate_config_sweep(axi_state)
        assert sv is not None
        assert "class seq_config_sweep" in sv
        assert "Config combination" in sv
        # Should write to CR register (0x60)
        assert "32'h00000060" in sv

    def test_reads_status_register(self, improver, axi_state):
        sv = improver._generate_config_sweep(axi_state)
        assert sv is not None
        # Should read SR register (0x64)
        assert "32'h00000064" in sv

    def test_randomize_send_after_config(self, improver, axi_state):
        sv = improver._generate_config_sweep(axi_state)
        assert sv is not None
        assert "repeat (3)" in sv
        assert "txn.randomize()" in sv

    def test_combination_cap_32(self, improver, axi_state):
        sv = improver._generate_config_sweep(axi_state)
        assert sv is not None
        # Count unique combo comments
        combos = re.findall(r"Config combination \d+:", sv)
        assert len(combos) <= 32

    def test_empty_register_map(self, improver):
        state = {
            "task": {"module_name": "test"},
            "config": {},
            "iteration": 0,
            "protocol_flows": {
                "bus_field_mapping": {"we": "we", "addr": "addr", "data": "data"},
                "register_map": [],
            },
        }
        assert improver._generate_config_sweep(state) is None

    def test_no_config_fields(self, improver):
        """Register map with only status/data fields → no config sweep."""
        state = {
            "task": {"module_name": "test"},
            "config": {},
            "iteration": 0,
            "protocol_flows": {
                "bus_field_mapping": {"we": "we", "addr": "addr", "data": "data"},
                "register_map": [
                    {
                        "name": "STATUS",
                        "offset": 0x00,
                        "access": "ro",
                        "fields": [{"name": "busy", "bits": "0", "access": "ro"}],
                    },
                ],
            },
        }
        assert improver._generate_config_sweep(state) is None

    def test_syntactically_valid(self, improver, axi_state):
        sv = improver._generate_config_sweep(axi_state)
        assert sv is not None
        assert sv.count("class ") == 1
        assert sv.count("endclass") == 1


class TestFIFOStress:
    """Test _generate_fifo_stress() fill/drain/overflow."""

    def test_generates_fifo_stress(self, improver, axi_state):
        sv = improver._generate_fifo_stress(axi_state)
        assert sv is not None
        assert "class seq_fifo_stress" in sv
        # Fill TX FIFO
        assert "Fill TX FIFO" in sv
        assert "32'h00000068" in sv  # DTR addr
        # Drain RX FIFO
        assert "Drain RX FIFO" in sv
        assert "32'h0000006C" in sv  # DRR addr
        # Overflow
        assert "Overflow" in sv
        # Simultaneous push+pop
        assert "Simultaneous push+pop" in sv

    def test_no_tx_rx_returns_none(self, improver):
        state = {
            "task": {"module_name": "test"},
            "config": {},
            "iteration": 0,
            "protocol_flows": {
                "bus_field_mapping": {"we": "we", "addr": "addr", "data": "data"},
                "register_map": [
                    {"name": "CR", "offset": 0x00, "access": "rw", "fields": []},
                ],
            },
        }
        assert improver._generate_fifo_stress(state) is None

    def test_syntactically_valid(self, improver, axi_state):
        sv = improver._generate_fifo_stress(axi_state)
        assert sv is not None
        assert sv.count("class ") == 1
        assert sv.count("endclass") == 1
        assert sv.count("task body()") == 1
        assert sv.count("endtask") == 1


class TestRegisterMapLLM:
    """Test register_map formatting for LLM context."""

    def test_format_register_map(self):
        from haven.phases.llm_gap_analyzer import LLMGapAnalyzer
        reg_map = [
            {"addr": "0x60", "name": "CR", "access": "rw",
             "fields": [{"name": "CPOL", "bits": "3"}, {"name": "CPHA", "bits": "4"}]},
            {"addr": "0x64", "name": "SR", "access": "ro",
             "fields": [{"name": "TX_FULL", "bits": "3"}]},
        ]
        table = LLMGapAnalyzer._format_register_map(reg_map)
        assert "| Addr |" in table
        assert "CPOL" in table
        assert "CPHA" in table
        assert "TX_FULL" in table

    def test_format_empty_register_map(self):
        from haven.phases.llm_gap_analyzer import LLMGapAnalyzer
        assert "no register map" in LLMGapAnalyzer._format_register_map(None)
        assert "no register map" in LLMGapAnalyzer._format_register_map([])
