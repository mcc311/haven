"""Tests for DSL schema parsing and codegen."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from haven.dsl.schema import (
    BFMActionStep,
    BusFieldMapping,
    DSLSequenceSet,
    DelayStep,
    MemoryWriteStep,
    PollStep,
    RandomizeSendStep,
    RegisterReadStep,
    RegisterWriteStep,
)
from haven.dsl.codegen import DSLCodegen

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def can_dsl() -> DSLSequenceSet:
    """Load hand-written CAN DSL fixture."""
    raw = json.loads((FIXTURES / "can_dsl_handwritten.json").read_text())
    return DSLSequenceSet(**raw)


@pytest.fixture
def can_bus_mapping() -> BusFieldMapping:
    return BusFieldMapping(
        addr="wb_adr_i",
        data="wb_dat_i",
        we="wb_we_i",
        read_data="wb_dat_o",
        sel="wb_sel_i",
        nop_addr="8'h00",
    )


class TestDSLSchema:
    """Test Pydantic schema parsing and validation."""

    def test_load_fixture(self, can_dsl: DSLSequenceSet):
        assert can_dsl.module_name == "can_top"
        assert len(can_dsl.sequences) == 3

    def test_init_sequence_steps(self, can_dsl: DSLSequenceSet):
        init = can_dsl.sequences[0]
        assert init.name == "can_top_init_seq"
        assert len(init.steps) == 8
        # First 7 are register_write, last is delay
        for step in init.steps[:7]:
            assert isinstance(step, RegisterWriteStep)
        assert isinstance(init.steps[7], DelayStep)

    def test_self_test_sequence_steps(self, can_dsl: DSLSequenceSet):
        st = can_dsl.sequences[1]
        assert st.name == "can_top_self_test_tx_rx_seq"
        # Has locals
        assert len(st.locals) == 2
        assert st.locals[0].name == "status_reg"
        # Has poll step
        poll_steps = [s for s in st.steps if isinstance(s, PollStep)]
        assert len(poll_steps) == 1
        assert poll_steps[0].timeout == 5000
        assert poll_steps[0].store == "status_reg"
        # Has register_read step
        read_steps = [s for s in st.steps if isinstance(s, RegisterReadStep)]
        assert len(read_steps) == 1
        assert read_steps[0].store == "rx_data"

    def test_crv_sequence(self, can_dsl: DSLSequenceSet):
        crv = can_dsl.sequences[2]
        assert len(crv.steps) == 1
        step = crv.steps[0]
        assert isinstance(step, RandomizeSendStep)
        assert step.repeat == 10000
        assert len(step.constraints) == 1

    def test_discriminator_rejects_invalid(self):
        """Ensure invalid step type fails validation."""
        with pytest.raises(Exception):
            DSLSequenceSet(**{
                "module_name": "test",
                "sequences": [{
                    "name": "bad",
                    "description": "bad",
                    "steps": [{"type": "nonexistent", "name": "x"}],
                }],
            })

    def test_params(self, can_dsl: DSLSequenceSet):
        init = can_dsl.sequences[0]
        assert len(init.params) == 2
        assert init.params[0].name == "bus_timing0"
        assert init.params[0].range.low == 0
        assert init.params[0].range.high == 255


class TestDSLCodegen:
    """Test deterministic DSL → SV codegen."""

    def test_generates_all_sequences(self, can_dsl, can_bus_mapping):
        codegen = DSLCodegen()
        results = codegen.generate(can_dsl, can_bus_mapping)
        assert len(results) == 3

    def test_init_sequence_sv(self, can_dsl, can_bus_mapping):
        codegen = DSLCodegen()
        results = codegen.generate(can_dsl, can_bus_mapping)
        init_sv = results[0]

        # Class declaration
        assert "class can_top_init_seq extends uvm_sequence" in init_sv
        assert "`uvm_object_utils(can_top_init_seq)" in init_sv

        # Params
        assert "static int bus_timing0 = 67;" in init_sv
        assert "$value$plusargs" in init_sv

        # Register writes use bus mapping
        assert "txn.wb_adr_i = 8'h00;" in init_sv
        assert "txn.wb_dat_i = 8'h01;" in init_sv
        assert "txn.wb_we_i = 1'b1;" in init_sv
        assert "txn.wb_sel_i = 4'hF;" in init_sv

        # Has delay step
        assert "10 cycle delay" in init_sv

    def test_poll_sequence_sv(self, can_dsl, can_bus_mapping):
        codegen = DSLCodegen()
        results = codegen.generate(can_dsl, can_bus_mapping)
        st_sv = results[1]

        # Local variable declarations
        assert "logic [7:0] status_reg;" in st_sv
        assert "logic [7:0] rx_data;" in st_sv

        # Poll structure
        assert "do begin" in st_sv
        assert "status_reg = txn.wb_dat_o;" in st_sv
        assert "status_reg[2] == 1'b1" in st_sv
        assert "_poll_n < 5000" in st_sv
        assert "`uvm_error" in st_sv

        # Register read
        assert "rx_data = txn.wb_dat_o;" in st_sv

    def test_crv_sequence_sv(self, can_dsl, can_bus_mapping):
        codegen = DSLCodegen()
        results = codegen.generate(can_dsl, can_bus_mapping)
        crv_sv = results[2]

        assert "repeat (10000)" in crv_sv
        assert "txn.randomize()" in crv_sv
        assert "wb_we_i dist" in crv_sv

    def test_no_bus_mapping_skips_register_ops(self, can_dsl):
        """Without bus mapping, register_write/read/poll steps are skipped."""
        codegen = DSLCodegen()
        results = codegen.generate(can_dsl, bus_mapping=None)

        # Init sequence: all register_write + delay → all skipped
        init_sv = results[0]
        assert "Skipped register_write" in init_sv
        assert "Skipped delay" in init_sv

        # CRV sequence: randomize_send still works
        crv_sv = results[2]
        assert "repeat (10000)" in crv_sv

    def test_valid_sv_structure(self, can_dsl, can_bus_mapping):
        """Check all generated sequences have valid class/endclass structure."""
        codegen = DSLCodegen()
        results = codegen.generate(can_dsl, can_bus_mapping)

        for sv in results:
            assert sv.count("class ") == 1
            assert sv.count("endclass") == 1
            assert sv.count("task body()") == 1
            assert sv.count("endtask") == 1
            # Declarations before statements
            body_match = re.search(r"task body\(\);(.*?)endtask", sv, re.DOTALL)
            assert body_match is not None

    def test_simple_design_randomize_only(self):
        """Simple design (ALU) with no bus mapping produces only randomize_send."""
        dsl = DSLSequenceSet(
            module_name="alu",
            sequences=[{
                "name": "alu_crv_seq",
                "description": "Constrained random ALU operations",
                "steps": [{
                    "type": "randomize_send",
                    "name": "random_ops",
                    "repeat": 5000,
                    "constraints": [],
                }],
            }],
        )
        codegen = DSLCodegen()
        results = codegen.generate(dsl, bus_mapping=None)
        assert len(results) == 1
        assert "repeat (5000)" in results[0]
        assert "class alu_crv_seq extends uvm_sequence" in results[0]

    def test_constraint_safety_drops_nonrand(self):
        """Constraints on non-rand fields are dropped."""
        seq_item_code = """
        class ethmac_seq_item extends uvm_sequence_item;
          rand logic [31:0] wb_adr_i;
          rand logic [31:0] wb_dat_i;
          rand logic        wb_we_i;
          logic             wb_cyc_i;
          logic             wb_stb_i;
          logic             wb_ack_o;
          logic [31:0]      wb_dat_o;
        endclass
        """
        dsl = DSLSequenceSet(
            module_name="ethmac",
            sequences=[{
                "name": "ethmac_crv_seq",
                "description": "CRV",
                "steps": [{
                    "type": "randomize_send",
                    "name": "random_traffic",
                    "repeat": 10000,
                    "constraints": [
                        "wb_cyc_i == 1'b1",
                        "wb_stb_i == 1'b1",
                        "wb_we_i dist {1'b1 := 60, 1'b0 := 40}",
                    ],
                }],
            }],
        )
        bus_mapping = BusFieldMapping(
            addr="wb_adr_i", data="wb_dat_i", we="wb_we_i",
            read_data="wb_dat_o", cyc="wb_cyc_i", stb="wb_stb_i", ack="wb_ack_o",
        )
        codegen = DSLCodegen()
        results = codegen.generate(dsl, bus_mapping, seq_item_code=seq_item_code)
        sv = results[0]
        # Non-rand + handshake constraints should be dropped
        assert "wb_cyc_i" not in sv
        assert "wb_stb_i" not in sv
        # Rand constraint should be kept
        assert "wb_we_i dist" in sv

    def test_constraint_safety_all_dropped_falls_back_to_plain(self):
        """When all constraints reference non-rand fields, emit plain randomize()."""
        seq_item_code = """
        class test_seq_item extends uvm_sequence_item;
          rand logic [7:0] data;
          logic             ack;
        endclass
        """
        dsl = DSLSequenceSet(
            module_name="test",
            sequences=[{
                "name": "test_seq",
                "description": "test",
                "steps": [{
                    "type": "randomize_send",
                    "name": "bad_constraints",
                    "repeat": 100,
                    "constraints": ["ack == 1'b1"],
                }],
            }],
        )
        codegen = DSLCodegen()
        results = codegen.generate(dsl, seq_item_code=seq_item_code)
        sv = results[0]
        assert "assert(txn.randomize());" in sv
        assert "with {" not in sv

    def test_memory_write_step(self):
        """memory_write step emits backdoor_write call."""
        dsl = DSLSequenceSet(
            module_name="ethmac",
            sequences=[{
                "name": "ethmac_dma_seq",
                "description": "DMA test",
                "steps": [{
                    "type": "memory_write",
                    "name": "write_tx_bd",
                    "addr": "32'h0000_0400",
                    "value": "32'hDEADBEEF",
                }],
            }],
        )
        bfm_configs = [{"protocol": "wishbone_slave", "signals": {}, "params": {}}]
        codegen = DSLCodegen()
        results = codegen.generate(dsl, bfm_configs=bfm_configs)
        sv = results[0]
        assert "backdoor_write" in sv
        assert "32'h0000_0400" in sv
        assert "32'hDEADBEEF" in sv
        assert "$root.ethmac_top.u_wishbone_slave_bfm" in sv

    def test_memory_write_fallback_bus_write(self):
        """memory_write without BFM falls back to bus write transaction."""
        dsl = DSLSequenceSet(
            module_name="ethmac",
            sequences=[{
                "name": "ethmac_bd_init_seq",
                "description": "BD init via bus write",
                "steps": [{
                    "type": "memory_write",
                    "name": "write_tx_bd",
                    "addr": "32'h0000_0400",
                    "value": "32'hDEADBEEF",
                }],
            }],
        )
        bus_mapping = BusFieldMapping(
            addr="wb_adr_i", data="wb_dat_i", we="wb_we_i",
            read_data="wb_dat_o", sel="wb_sel_i",
        )
        codegen = DSLCodegen()
        # No bfm_configs — should fall back to bus write
        results = codegen.generate(dsl, bus_mapping=bus_mapping)
        sv = results[0]
        assert "backdoor_write" not in sv
        assert "bus-write fallback" in sv
        assert "wb_adr_i" in sv
        assert "32'h0000_0400" in sv
        assert "32'hDEADBEEF" in sv
        assert "start_item" in sv
        assert "finish_item" in sv

    def test_bfm_action_step(self):
        """bfm_action step uses virtual interface handle via uvm_config_db."""
        dsl = DSLSequenceSet(
            module_name="ethmac",
            sequences=[{
                "name": "ethmac_rx_seq",
                "description": "RX frame test",
                "steps": [{
                    "type": "bfm_action",
                    "name": "inject_frame",
                    "bfm": "mii_phy",
                    "action": "send_frame",
                    "params": {
                        "dst_mac": "48'hFFFFFFFFFFFF",
                        "eth_type": "16'h0800",
                        "payload_len": "64",
                    },
                }],
            }],
        )
        bfm_configs = [{"protocol": "mii_phy", "signals": {}, "params": {}}]
        codegen = DSLCodegen()
        results = codegen.generate(dsl, bfm_configs=bfm_configs)
        sv = results[0]
        assert "send_frame" in sv
        assert "mii_phy_bfm_h.send_frame" in sv
        assert "virtual mii_phy_bfm" in sv
        assert "uvm_config_db" in sv
        assert "48'hFFFFFFFFFFFF" in sv

    def test_new_step_types_in_schema(self):
        """memory_write and bfm_action parse correctly via discriminated union."""
        dsl = DSLSequenceSet(**{
            "module_name": "test",
            "sequences": [{
                "name": "test_seq",
                "description": "test",
                "steps": [
                    {"type": "memory_write", "name": "mw", "addr": "0", "value": "0"},
                    {"type": "bfm_action", "name": "ba", "bfm": "mii_phy",
                     "action": "send_frame", "params": {"len": "64"}},
                ],
            }],
        })
        assert isinstance(dsl.sequences[0].steps[0], MemoryWriteStep)
        assert isinstance(dsl.sequences[0].steps[1], BFMActionStep)
