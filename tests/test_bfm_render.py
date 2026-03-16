"""Unit tests for BFM template rendering."""

import pytest

from haven.dsl.schema import BFMConfig
from haven.utils.bfm_renderer import BFMRenderer


@pytest.fixture
def renderer():
    return BFMRenderer()


# ── Template rendering tests ──────────────────────────────────


class TestWishboneBFM:
    def test_renders_default(self, renderer):
        cfg = BFMConfig(
            protocol="wishbone_slave",
            signals={"cyc_i": "wb_cyc_i", "stb_i": "wb_stb_i",
                     "we_i": "wb_we_i", "adr_i": "wb_adr_i",
                     "dat_i": "wb_dat_i", "dat_o": "wb_dat_o",
                     "ack_o": "wb_ack_o"},
            params={"data_width": 32, "addr_width": 32,
                    "wait_states": 0, "mem_depth": 256},
        )
        sv = renderer.render(cfg)
        assert "interface wishbone_slave_bfm" in sv
        assert "ack_o" in sv
        assert "endinterface" in sv

    def test_renders_with_sel(self, renderer):
        cfg = BFMConfig(
            protocol="wishbone_slave",
            signals={"cyc_i": "wb_cyc_i", "stb_i": "wb_stb_i",
                     "we_i": "wb_we_i", "adr_i": "wb_adr_i",
                     "dat_i": "wb_dat_i", "dat_o": "wb_dat_o",
                     "ack_o": "wb_ack_o", "sel": "wb_sel_i"},
            params={"data_width": 8},
        )
        sv = renderer.render(cfg)
        assert "sel_i" in sv

    def test_8bit_data_width(self, renderer):
        cfg = BFMConfig(
            protocol="wishbone_slave",
            signals={"cyc_i": "wb_cyc_i", "stb_i": "wb_stb_i"},
            params={"data_width": 8},
        )
        sv = renderer.render(cfg)
        assert "DATA_WIDTH  = 8" in sv


class TestMIIBFM:
    def test_renders(self, renderer):
        cfg = BFMConfig(
            protocol="mii_phy",
            signals={"txd": "mtxd", "tx_en": "mtxen",
                     "rxd": "mrxd", "rx_dv": "mrx_dv"},
            params={"clk_div": 2},
        )
        sv = renderer.render(cfg)
        assert "interface mii_phy_bfm" in sv
        assert "rx_clk" in sv
        assert "endinterface" in sv


class TestSPIBFM:
    def test_renders(self, renderer):
        cfg = BFMConfig(
            protocol="spi_slave",
            signals={"sclk": "sclk_pad_o", "mosi": "mosi_pad_o",
                     "miso": "miso_pad_i", "ss_n": "ss_pad_o"},
            params={"data_width": 8, "cpol": 0, "cpha": 0},
        )
        sv = renderer.render(cfg)
        assert "interface spi_slave_bfm" in sv
        assert "miso" in sv
        assert "endinterface" in sv


class TestI2CBFM:
    def test_renders(self, renderer):
        cfg = BFMConfig(
            protocol="i2c_slave",
            signals={"sda": "sda_pad_io", "scl": "scl_pad_i"},
            params={"slave_addr": "7'h50", "reg_depth": 16},
        )
        sv = renderer.render(cfg)
        assert "interface i2c_slave_bfm" in sv
        assert "ADDR_7BIT" in sv
        assert "endinterface" in sv


class TestSDRAMBFM:
    def test_renders(self, renderer):
        cfg = BFMConfig(
            protocol="sdram_model",
            signals={"cs_n": "sdr_cs_n", "ras_n": "sdr_ras_n",
                     "cas_n": "sdr_cas_n", "we_n": "sdr_we_n",
                     "ba": "sdr_ba", "addr": "sdr_addr",
                     "dq": "sdr_dq", "dqm": "sdr_dqm"},
            params={"data_width": 16, "addr_width": 13,
                    "cas_latency": 2},
        )
        sv = renderer.render(cfg)
        assert "interface sdram_model_bfm" in sv
        assert "CAS_LATENCY" in sv
        assert "endinterface" in sv


class TestRenderAll:
    def test_multiple_bfms(self, renderer):
        configs = [
            BFMConfig(protocol="wishbone_slave",
                      signals={"cyc_i": "wb_cyc_i"},
                      params={"data_width": 32}),
            BFMConfig(protocol="mii_phy",
                      signals={"txd": "mtxd"},
                      params={}),
        ]
        result = renderer.render_all(configs)
        assert "bfm_wishbone_slave" in result
        assert "bfm_mii_phy" in result
        assert len(result) == 2

    def test_duplicate_protocol_disambiguated(self, renderer):
        configs = [
            BFMConfig(protocol="wishbone_slave",
                      signals={"cyc_i": "wb_cyc_i"}, params={}),
            BFMConfig(protocol="wishbone_slave",
                      signals={"cyc_i": "m_wb_cyc_i"}, params={}),
        ]
        result = renderer.render_all(configs)
        assert len(result) == 2
        assert "bfm_wishbone_slave" in result
        assert "bfm_wishbone_slave_2" in result


# ── DSL init_steps test ───────────────────────────────────────


class TestDSLInitSteps:
    def test_init_steps_rendered(self):
        from haven.dsl.schema import (
            DSLSequence, DSLSequenceSet,
            RegisterWriteStep, RandomizeSendStep, BusFieldMapping,
        )
        from haven.dsl.codegen import DSLCodegen

        seq = DSLSequence(
            name="test_with_init",
            description="test",
            init_steps=[
                RegisterWriteStep(name="cfg_mode", addr="8'h00", value="8'h01"),
            ],
            steps=[
                RandomizeSendStep(name="random_tx", repeat=10, constraints=[]),
            ],
        )
        dsl_set = DSLSequenceSet(module_name="can_top", sequences=[seq])
        bus_mapping = BusFieldMapping(
            addr="wb_adr_i", data="wb_dat_i", we="wb_we_i",
            read_data="wb_dat_o",
        )

        codegen = DSLCodegen()
        results = codegen.generate(dsl_set, bus_mapping)
        assert len(results) == 1
        sv = results[0]
        # Init steps should appear before main steps
        init_pos = sv.find("=== Initialization ===")
        main_pos = sv.find("random_tx")
        assert init_pos != -1, "init_steps section not found"
        assert main_pos != -1, "main steps not found"
        assert init_pos < main_pos, "init_steps should come before main steps"
        assert "cfg_mode" in sv
