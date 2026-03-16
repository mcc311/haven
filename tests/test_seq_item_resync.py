"""Tests for seq_item early compile check + DSL codegen re-sync."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from haven.graph.compile_utils import (
    compile_check_seq_item,
    resync_sequences,
)


# ── Fixtures ──────────────────────────────────────────────────────

INTERFACE_CODE = """\
interface alu_top_interface(input logic clk, input logic rst);
  logic [31:0] a;
  logic [31:0] b;
  logic [3:0] op;
  logic start;
  logic [31:0] result;
  logic done;
endinterface
"""

SEQ_ITEM_OK = """\
class alu_top_seq_item extends uvm_sequence_item;
  `uvm_object_utils(alu_top_seq_item)
  rand logic [31:0] a;
  rand logic [31:0] b;
  rand logic [3:0] op;
  rand logic start;
  logic [31:0] result;
  logic done;
  function new(string name = "alu_top_seq_item");
    super.new(name);
  endfunction
endclass
"""

SEQ_ITEM_BROKEN = """\
class alu_top_seq_item extends uvm_sequence_item;
  `uvm_object_utils(alu_top_seq_item)
  rand logic [31:0] a;
  rand logic [31:0] b;
  rand tri [3:0] op;  // ERROR: tri is not valid in class
  logic [31:0] result;
endclass
"""


def _make_state(*, seq_item: str = SEQ_ITEM_OK, dsl_sequences=None):
    """Build a minimal HAVENState-like dict."""
    return {
        "task": {"module_name": "alu_top", "root": "/tmp", "rtl_files": []},
        "config": {},
        "components": {
            "interface": INTERFACE_CODE,
            "seq_item": seq_item,
        },
        "sequences": ["// sequence 1 placeholder"],
        "blueprint": {
            "data_contracts": {"seq_item_fields": []},
            "bfm_configs": [],
        },
        "protocol_flows": {},
        "dsl_sequences": dsl_sequences,
    }


# ── compile_check_seq_item tests ──────────────────────────────


class TestCompileCheckSeqItem:
    """Tests for the early seq_item compile check (Phase 3.5)."""

    @patch("haven.graph.compile_utils.vcs_syntax_check")
    def test_pass_on_first_attempt(self, mock_vcs):
        """If VCS passes immediately, no LLM call needed."""
        mock_vcs.return_value = {"ok": True, "log": "", "errors": []}
        state = _make_state()
        components = dict(state["components"])

        result = compile_check_seq_item(state, components)

        assert result["seq_item"] == SEQ_ITEM_OK
        assert mock_vcs.call_count == 1

    @patch("haven.graph.compile_utils.LLMClient")
    @patch("haven.graph.compile_utils.fix_component")
    @patch("haven.graph.compile_utils.vcs_syntax_check")
    def test_fix_on_failure(self, mock_vcs, mock_fix, mock_llm_cls):
        """If VCS fails, LLM fix is called and seq_item updated."""
        mock_vcs.side_effect = [
            {"ok": False, "log": "", "errors": ["Error-[TIVT] tri not allowed"]},
            {"ok": True, "log": "", "errors": []},
        ]
        mock_fix.return_value = SEQ_ITEM_OK

        state = _make_state(seq_item=SEQ_ITEM_BROKEN)
        components = dict(state["components"])

        result = compile_check_seq_item(state, components)

        assert result["seq_item"] == SEQ_ITEM_OK
        assert mock_vcs.call_count == 2
        assert mock_fix.call_count == 1
        # Verify fix was called with correct args
        call_args = mock_fix.call_args
        assert call_args[0][1] == "seq_item"  # comp_name

    @patch("haven.graph.compile_utils.LLMClient")
    @patch("haven.graph.compile_utils.vcs_syntax_check")
    def test_exhausted_retries(self, mock_vcs, mock_llm_cls):
        """If all attempts fail, returns best-effort components."""
        mock_vcs.return_value = {"ok": False, "log": "", "errors": ["Error-[X]"]}

        state = _make_state(seq_item=SEQ_ITEM_BROKEN)
        state["config"] = {}
        components = dict(state["components"])

        with patch("haven.graph.compile_utils.fix_component", return_value=SEQ_ITEM_BROKEN):
            result = compile_check_seq_item(state, components, max_attempts=2)

        # Should still return components (best-effort)
        assert "seq_item" in result
        assert mock_vcs.call_count == 2

    @patch("haven.graph.compile_utils.vcs_syntax_check")
    def test_no_seq_item_skips(self, mock_vcs):
        """If no seq_item in components, skip check entirely."""
        state = _make_state()
        components = {"interface": INTERFACE_CODE}  # no seq_item

        result = compile_check_seq_item(state, components)

        assert mock_vcs.call_count == 0
        assert result == components


# ── resync_sequences tests ──────────────────────────────────


class TestResyncSequences:
    """Tests for DSL codegen re-sync after seq_item modification."""

    def test_no_dsl_sequences_returns_original(self):
        """If no stored DSL, return original sequences unchanged."""
        state = _make_state(dsl_sequences=None)
        state["sequences"] = ["// original seq"]

        result = resync_sequences(state, state["components"])

        assert result == ["// original seq"]

    @patch("haven.graph.compile_utils.DSLCodegen")
    def test_resync_calls_codegen(self, MockCodegen):
        """Re-sync should instantiate DSLCodegen and call generate."""
        mock_codegen = MockCodegen.return_value
        mock_codegen.generate.return_value = ["// re-synced seq 1", "// re-synced seq 2"]

        dsl_raw = {
            "module_name": "alu_top",
            "sequences": [
                {
                    "name": "test_seq",
                    "description": "test",
                    "steps": [
                        {"type": "randomize_send", "name": "send", "repeat": 10, "constraints": []}
                    ],
                }
            ],
        }
        state = _make_state(dsl_sequences=dsl_raw)

        result = resync_sequences(state, state["components"])

        assert mock_codegen.generate.call_count == 1
        assert len(result) == 2
        assert result[0] == "// re-synced seq 1"

    @patch("haven.graph.compile_utils.qualify_bare_enums", side_effect=lambda seqs, *a, **kw: seqs)
    @patch("haven.graph.compile_utils.DSLCodegen")
    def test_resync_qualifies_enums(self, MockCodegen, mock_qualify):
        """Re-sync should call qualify_bare_enums post-processing."""
        mock_codegen = MockCodegen.return_value
        mock_codegen.generate.return_value = ["// seq"]

        dsl_raw = {
            "module_name": "alu_top",
            "sequences": [
                {
                    "name": "test_seq",
                    "description": "test",
                    "steps": [
                        {"type": "randomize_send", "name": "send", "repeat": 5, "constraints": []}
                    ],
                }
            ],
        }
        state = _make_state(seq_item=SEQ_ITEM_OK, dsl_sequences=dsl_raw)

        resync_sequences(state, state["components"])

        assert mock_qualify.call_count == 1
