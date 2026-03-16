"""Unit tests for BFM signal matching, derivation, fill logic, and rendering."""

import pytest

from haven.graph.bfm_utils import (
    _match_port,
    _BFM_LOGICAL_PORTS,
    fill_missing_bfm_signals,
    fill_empty_bfm_signals,
    derive_bfm_configs,
    drop_conflicting_bfms,
)
from haven.dsl.schema import BFMConfig
from haven.utils.bfm_renderer import BFMRenderer


# ── _match_port tests ────────────────────────────────────────


class TestMatchPort:
    """Test the core port-name matching function."""

    def test_exact_match(self):
        assert _match_port("mosi", {"mosi", "miso"}) == "mosi"

    def test_suffix_match(self):
        assert _match_port("sclk", {"sclk_pad_o", "mosi_pad_o"}) == "sclk_pad_o"

    def test_suffix_match_with_underscore(self):
        assert _match_port("mosi", {"spi_mosi_o", "spi_miso_i"}) == "spi_mosi_o"

    def test_normalized_match_strips_o_suffix(self):
        assert _match_port("mosi", {"spi_mosi_o"}) == "spi_mosi_o"

    def test_normalized_match_strips_i_suffix(self):
        assert _match_port("miso", {"spi_miso_i"}) == "spi_miso_i"

    def test_normalized_match_strips_pad_o(self):
        assert _match_port("sclk", {"sclk_pad_o"}) == "sclk_pad_o"

    def test_single_char_prefix_stripping(self):
        """MII ports like mtxd_pad_o should match 'txd' via prefix strip."""
        assert _match_port("txd", {"mtxd_pad_o"}) == "mtxd_pad_o"

    def test_single_char_prefix_rxd(self):
        assert _match_port("rxd", {"mrxd_pad_i"}) == "mrxd_pad_i"

    def test_alias_ss_n_to_cs(self):
        """ss_n should match spi_cs_o via alias 'cs'."""
        assert _match_port("ss_n", {"spi_cs_o", "spi_clk_o"}) == "spi_cs_o"

    def test_alias_sclk_to_spi_clk(self):
        """sclk should match spi_clk_o via alias 'spi_clk'."""
        assert _match_port("sclk", {"spi_clk_o", "spi_cs_o"}) == "spi_clk_o"

    def test_alias_col_to_coll(self):
        """col should match mcoll_pad_i via alias 'coll'."""
        assert _match_port("col", {"mcoll_pad_i"}) == "mcoll_pad_i"

    def test_no_false_match_sclk_to_clk(self):
        """sclk must NOT match bare clk_i (too short for containment)."""
        # When clk_i is not excluded by the caller, _match_port alone
        # would still skip it because 'sclk' != 'clk' (exact/suffix fail)
        # and containment requires min 4 chars (clk=3 chars < 4).
        assert _match_port("sclk", {"clk_i"}) is None

    def test_no_match_returns_none(self):
        assert _match_port("nonexistent", {"foo", "bar"}) is None

    def test_containment_4char_minimum(self):
        """Containment requires min 4 chars on shorter side."""
        # 'mosi' (4 chars) in 'spi_mosi' should match
        assert _match_port("mosi", {"spi_mosi_o"}) == "spi_mosi_o"

    def test_rx_dv_match(self):
        assert _match_port("rx_dv", {"mrxdv_pad_i"}) == "mrxdv_pad_i"

    def test_tx_en_match(self):
        assert _match_port("tx_en", {"mtx_en_pad_o"}) == "mtx_en_pad_o"


# ── Design-specific matching tests ───────────────────────────


class TestMatchPortUESPI:
    """Regression test for ultraembedded SPI port matching."""

    PORTS = {"spi_clk_o", "spi_mosi_o", "spi_miso_i", "spi_cs_o", "intr_o"}

    @pytest.mark.parametrize("logical,expected", [
        ("sclk", "spi_clk_o"),
        ("mosi", "spi_mosi_o"),
        ("miso", "spi_miso_i"),
        ("ss_n", "spi_cs_o"),
    ])
    def test_ue_spi_ports(self, logical, expected):
        assert _match_port(logical, self.PORTS) == expected


class TestMatchPortOriginalSPI:
    """Regression test for original OpenCores SPI."""

    PORTS = {"sclk_pad_o", "mosi_pad_o", "miso_pad_i", "ss_pad_o"}

    @pytest.mark.parametrize("logical,expected", [
        ("sclk", "sclk_pad_o"),
        ("mosi", "mosi_pad_o"),
        ("miso", "miso_pad_i"),
        ("ss_n", "ss_pad_o"),
    ])
    def test_original_spi_ports(self, logical, expected):
        assert _match_port(logical, self.PORTS) == expected


class TestMatchPortETHMAC:
    """Regression test for ETHMAC MII port matching."""

    PORTS = {
        "mtxd_pad_o", "mtx_en_pad_o", "mtxerr_pad_o",
        "mrxd_pad_i", "mrxdv_pad_i", "mrxerr_pad_i",
        "mrx_clk_pad_i", "mtx_clk_pad_i", "mcoll_pad_i", "mcrs_pad_i",
    }

    @pytest.mark.parametrize("logical,expected", [
        ("txd", "mtxd_pad_o"),
        ("tx_en", "mtx_en_pad_o"),
        ("rxd", "mrxd_pad_i"),
        ("rx_dv", "mrxdv_pad_i"),
        ("rx_clk", "mrx_clk_pad_i"),
        ("tx_clk", "mtx_clk_pad_i"),
        ("col", "mcoll_pad_i"),
        ("crs", "mcrs_pad_i"),
    ])
    def test_ethmac_mii_ports(self, logical, expected):
        assert _match_port(logical, self.PORTS) == expected


# ── fill_missing_bfm_signals tests ──────────────────────────


class _FakeProtocolFlows:
    """Minimal stand-in for ProtocolFlows."""
    def __init__(self, bfm_configs):
        self.bfm_configs = bfm_configs


class TestFillMissingBFMSignals:
    """Test auto-fill of missing BFM signal mappings."""

    def _make_blueprint(self, inputs, outputs, clock="clk_i", reset="rst_i"):
        return {
            "clock": {"port": clock},
            "reset": {"name": reset},
            "io_specification": {
                "inputs": [{"name": n} for n in inputs],
                "outputs": [{"name": n} for n in outputs],
                "inouts": [],
            },
        }

    def test_fills_sclk_and_ss_for_ue_spi(self):
        """The bug that started this: sclk and ss_n were missing for ue_spi."""
        bfm = BFMConfig(
            protocol="spi_slave",
            signals={"mosi": "spi_mosi_o", "miso": "spi_miso_i"},
            params={},
        )
        pf = _FakeProtocolFlows([bfm])
        bp = self._make_blueprint(
            inputs=["spi_miso_i"],
            outputs=["spi_clk_o", "spi_mosi_o", "spi_cs_o", "intr_o"],
        )
        fill_missing_bfm_signals(pf, bp)
        assert bfm.signals["sclk"] == "spi_clk_o"
        assert bfm.signals["ss_n"] == "spi_cs_o"

    def test_does_not_match_clock_port(self):
        """sclk must not accidentally match the system clock."""
        bfm = BFMConfig(
            protocol="spi_slave",
            signals={"mosi": "spi_mosi_o", "miso": "spi_miso_i"},
            params={},
        )
        pf = _FakeProtocolFlows([bfm])
        bp = self._make_blueprint(
            inputs=["spi_miso_i"],
            outputs=["spi_clk_o", "spi_mosi_o", "spi_cs_o"],
            clock="clk_i",
        )
        fill_missing_bfm_signals(pf, bp)
        assert bfm.signals.get("sclk") == "spi_clk_o"
        assert bfm.signals.get("sclk") != "clk_i"

    def test_uses_port_default_when_no_match(self):
        """ss_n gets port_defaults fallback when no DUT port matches."""
        bfm = BFMConfig(
            protocol="spi_slave",
            signals={"sclk": "sclk_o", "mosi": "mosi_o", "miso": "miso_i"},
            params={},
        )
        pf = _FakeProtocolFlows([bfm])
        bp = self._make_blueprint(
            inputs=["miso_i"],
            outputs=["sclk_o", "mosi_o"],  # no CS port
        )
        fill_missing_bfm_signals(pf, bp)
        assert "ss_n" not in bfm.signals
        assert bfm.params.get("port_defaults", {}).get("ss_n") == "1'b0"

    def test_no_fill_when_complete(self):
        """No changes when all signals are already mapped."""
        bfm = BFMConfig(
            protocol="spi_slave",
            signals={"sclk": "sclk_o", "mosi": "mosi_o",
                     "miso": "miso_i", "ss_n": "cs_o"},
            params={},
        )
        pf = _FakeProtocolFlows([bfm])
        bp = self._make_blueprint(
            inputs=["miso_i"],
            outputs=["sclk_o", "mosi_o", "cs_o"],
        )
        fill_missing_bfm_signals(pf, bp)
        assert bfm.signals == {
            "sclk": "sclk_o", "mosi": "mosi_o",
            "miso": "miso_i", "ss_n": "cs_o",
        }

    def test_excludes_already_mapped_ports(self):
        """A DUT port already mapped to one BFM signal should not be re-used."""
        bfm = BFMConfig(
            protocol="spi_slave",
            signals={"mosi": "spi_mosi_o"},
            params={},
        )
        pf = _FakeProtocolFlows([bfm])
        bp = self._make_blueprint(
            inputs=["spi_miso_i"],
            outputs=["spi_clk_o", "spi_mosi_o", "spi_cs_o"],
        )
        fill_missing_bfm_signals(pf, bp)
        # spi_mosi_o should not be matched again for sclk
        assert bfm.signals.get("sclk") != "spi_mosi_o"


# ── drop_conflicting_bfms tests ─────────────────────────────


class TestDropConflictingBFMs:
    def test_drops_bfm_when_output_conflicts(self):
        """Drop SPI slave BFM when miso is a DUT output (DUT is already slave)."""
        bfm = BFMConfig(
            protocol="spi_slave",
            signals={"sclk": "sclk", "mosi": "mosi", "miso": "miso"},
            params={},
        )
        pf = _FakeProtocolFlows([bfm])
        bp = {
            "io_specification": {
                "outputs": [{"name": "miso"}],  # DUT drives miso = DUT is slave
            },
        }
        drop_conflicting_bfms(pf, bp)
        assert len(pf.bfm_configs) == 0

    def test_keeps_bfm_when_no_conflict(self):
        bfm = BFMConfig(
            protocol="spi_slave",
            signals={"sclk": "sclk_o", "mosi": "mosi_o", "miso": "miso_i"},
            params={},
        )
        pf = _FakeProtocolFlows([bfm])
        bp = {
            "io_specification": {
                "outputs": [{"name": "sclk_o"}, {"name": "mosi_o"}],
            },
        }
        drop_conflicting_bfms(pf, bp)
        assert len(pf.bfm_configs) == 1


# ── UART BFM tests ──────────────────────────────────────────


class TestMatchPortUART:
    """Test UART serial BFM port matching."""

    @pytest.mark.parametrize("logical,ports,expected", [
        ("tx", {"tx_o", "rx_i"}, "tx_o"),
        ("rx", {"tx_o", "rx_i"}, "rx_i"),
        ("tx", {"uart_tx_o", "uart_rx_i"}, "uart_tx_o"),
        ("rx", {"uart_tx_o", "uart_rx_i"}, "uart_rx_i"),
    ])
    def test_uart_ports(self, logical, ports, expected):
        assert _match_port(logical, ports) == expected


class TestFillUARTBFM:
    def test_fills_uart_signals(self):
        bfm = BFMConfig(protocol="uart_serial", signals={}, params={})
        pf = _FakeProtocolFlows([bfm])
        bp = {
            "clock": {"port": "clk_i"}, "reset": {"name": "rst_i"},
            "io_specification": {
                "inputs": [{"name": "rx_i"}],
                "outputs": [{"name": "tx_o"}, {"name": "intr_o"}],
                "inouts": [],
            },
        }
        fill_missing_bfm_signals(pf, bp)
        assert bfm.signals["tx"] == "tx_o"
        assert bfm.signals["rx"] == "rx_i"


# ── GPIO BFM tests ──────────────────────────────────────────


class TestMatchPortGPIO:
    """Test GPIO BFM port matching."""

    PORTS = {"gpio_input_i", "gpio_output_o", "gpio_output_enable_o", "intr_o"}

    @pytest.mark.parametrize("logical,expected", [
        ("gpio_in", "gpio_input_i"),
        ("gpio_out", "gpio_output_o"),
        ("gpio_oe", "gpio_output_enable_o"),
    ])
    def test_gpio_ports(self, logical, expected):
        assert _match_port(logical, self.PORTS) == expected


class TestFillGPIOBFM:
    def test_fills_gpio_signals_via_fill_empty(self):
        """GPIO BFM should get all 3 signals via fill_empty_bfm_signals."""
        bfm = BFMConfig(protocol="gpio", signals={}, params={})
        pf = _FakeProtocolFlows([bfm])
        bp = {
            "clock": {"port": "clk_i"}, "reset": {"name": "rst_i"},
            "io_specification": {
                "inputs": [{"name": "gpio_input_i"}],
                "outputs": [{"name": "gpio_output_o"}, {"name": "gpio_output_enable_o"}, {"name": "intr_o"}],
                "inouts": [],
            },
        }
        fill_empty_bfm_signals(pf, bp)
        assert len(pf.bfm_configs) == 1
        sigs = pf.bfm_configs[0].signals
        assert sigs["gpio_in"] == "gpio_input_i"
        assert sigs["gpio_out"] == "gpio_output_o"
        assert sigs["gpio_oe"] == "gpio_output_enable_o"


# ── BFM rendering tests for new protocols ────────────────────


class TestUARTBFMRender:
    def test_renders(self):
        renderer = BFMRenderer()
        cfg = BFMConfig(
            protocol="uart_serial",
            signals={"tx": "tx_o", "rx": "rx_i"},
            params={"clk_freq": 1843200, "baudrate": 115200},
        )
        sv = renderer.render(cfg)
        assert "interface uart_serial_bfm" in sv
        assert "send_byte" in sv
        assert "tx_monitor" in sv
        assert "endinterface" in sv

    def test_custom_params(self):
        renderer = BFMRenderer()
        cfg = BFMConfig(
            protocol="uart_serial",
            signals={"tx": "tx_o", "rx": "rx_i"},
            params={"clk_freq": 50000000, "baudrate": 9600, "tx_count": 32},
        )
        sv = renderer.render(cfg)
        assert "CLK_FREQ = 50000000" in sv
        assert "BAUDRATE = 9600" in sv
        assert "TX_COUNT = 32" in sv


class TestGPIOBFMRender:
    def test_renders(self):
        renderer = BFMRenderer()
        cfg = BFMConfig(
            protocol="gpio",
            signals={"gpio_in": "gpio_input_i", "gpio_out": "gpio_output_o",
                     "gpio_oe": "gpio_output_enable_o"},
            params={"width": 32},
        )
        sv = renderer.render(cfg)
        assert "interface gpio_bfm" in sv
        assert "gpio_in" in sv
        assert "gpio_oe" in sv
        assert "endinterface" in sv

    def test_custom_width(self):
        renderer = BFMRenderer()
        cfg = BFMConfig(
            protocol="gpio",
            signals={"gpio_in": "gp_i"},
            params={"width": 16, "interval": 100},
        )
        sv = renderer.render(cfg)
        assert "WIDTH    = 16" in sv
        assert "INTERVAL = 100" in sv
