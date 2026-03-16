"""Unit tests for consolidated SV fixup dispatcher."""

from haven.utils.sv_fixups import (
    apply_post_generation_fixups,
    fix_excessive_bins,
    fix_invalid_enum_bins,
    fix_subscriber_vif_refs,
    fix_wb_driver_ack,
    qualify_bare_enums,
    remove_loopback_drives,
)


class TestFixWBDriverAck:
    def test_non_wb_driver_unchanged(self):
        code = "task drive_item; vif.data <= item.data; endtask"
        assert fix_wb_driver_ack(code) == code

    def test_already_has_ack_wait(self):
        code = "vif.cyc_i <= 1; while (!vif.ack_o) @(posedge vif.clk);"
        assert fix_wb_driver_ack(code) == code


class TestRemoveLoopbackDrives:
    def test_removes_target(self):
        code = "vif.tx_o <= data;\nvif.rx_i <= 1'b0;\nvif.we <= 1;"
        result = remove_loopback_drives(code, {"rx_i"})
        assert "rx_i" not in result
        assert "tx_o" in result
        assert "we" in result

    def test_no_targets_unchanged(self):
        code = "vif.data <= 1;"
        assert remove_loopback_drives(code, set()) == code


class TestFixExcessiveBins:
    def test_small_cp_kept(self):
        code = "cp_x: coverpoint txn.x {\n  bins a = {0};\n  bins b = {1};\n}"
        assert fix_excessive_bins(code) == code

    def test_large_cp_replaced(self):
        bins = "\n".join(f"  bins b{i} = {{{i}}};" for i in range(100))
        code = f"cp_x: coverpoint txn.x {{\n{bins}\n}}"
        result = fix_excessive_bins(code, max_bins=64)
        assert "auto_bin_max" in result
        assert "b99" not in result


class TestQualifyBareEnums:
    def test_qualifies_bare_member(self):
        seq_item = "typedef enum logic [1:0] {OP_ADD, OP_SUB} op_e;"
        seqs = ["item.op = OP_ADD;"]
        result = qualify_bare_enums(seqs, seq_item, "alu")
        assert "alu_seq_item::OP_ADD" in result[0]

    def test_already_qualified_unchanged(self):
        seq_item = "typedef enum logic [1:0] {OP_ADD, OP_SUB} op_e;"
        seqs = ["item.op = alu_seq_item::OP_ADD;"]
        result = qualify_bare_enums(seqs, seq_item, "alu")
        # Should not double-qualify
        assert result[0].count("alu_seq_item::") == 1


class TestApplyPostGenerationFixups:
    def test_dispatcher_runs_all(self):
        components = {
            "seq_item": "class seq_item; rand logic [1:0] x; endclass",
            "driver": "task drive; vif.data <= 1; endtask",
            "subscriber": "cp_x: coverpoint txn.x {\n  bins a = {0};\n}",
            "top": "module top; // UVM config\n  initial begin end\nendmodule",
        }
        result = apply_post_generation_fixups(
            components,
            seq_item_code=components["seq_item"],
        )
        # Should return all components (no crash)
        assert set(result.keys()) == set(components.keys())

class TestFixSubscriberVifRefs:
    def test_replaces_fixable_vif_with_txn(self):
        subscriber = (
            'class sub extends uvm_subscriber;\n'
            '  virtual my_if vif;\n'
            '  covergroup cg;\n'
            '    cp_out: coverpoint vif.data_o { bins b = {0}; }\n'
            '  endgroup\n'
            '  function new(string name, uvm_component parent);\n'
            '    super.new(name, parent);\n'
            '  endfunction\n'
            '  function void write(my_item t);\n'
            '    txn = t; cg.sample();\n'
            '  endfunction\n'
            'endclass'
        )
        seq_item = 'class my_item; bit [31:0] data_o; endclass'
        result = fix_subscriber_vif_refs(subscriber, seq_item)
        assert 'txn.data_o' in result
        assert 'vif.data_o' not in result

    def test_injects_build_phase_for_unfixable_vif(self):
        subscriber = (
            'class sub extends uvm_subscriber;\n'
            '  virtual my_if vif;\n'
            '  covergroup cg;\n'
            '    cp_out: coverpoint vif.unknown_sig { bins b = {0}; }\n'
            '  endgroup\n'
            '  function new(string name, uvm_component parent);\n'
            '    super.new(name, parent);\n'
            '  endfunction\n'
            '  function void write(my_item t);\n'
            '    txn = t; cg.sample();\n'
            '  endfunction\n'
            'endclass'
        )
        seq_item = 'class my_item; bit [31:0] data_o; endclass'
        result = fix_subscriber_vif_refs(subscriber, seq_item)
        # unknown_sig not in seq_item → vif ref stays, but build_phase injected
        assert 'vif.unknown_sig' in result
        assert 'build_phase' in result
        assert 'config_db' in result

    def test_no_injection_when_build_phase_exists(self):
        subscriber = (
            'class sub extends uvm_subscriber;\n'
            '  virtual my_if vif;\n'
            '  function void build_phase(uvm_phase phase);\n'
            '    super.build_phase(phase);\n'
            '    uvm_config_db#(virtual my_if)::get(this, "", "vif", vif);\n'
            '  endfunction\n'
            '  covergroup cg;\n'
            '    cp_out: coverpoint vif.unknown_sig { bins b = {0}; }\n'
            '  endgroup\n'
            '  function new(string name, uvm_component parent);\n'
            '    super.new(name, parent);\n'
            '  endfunction\n'
            'endclass'
        )
        seq_item = 'class my_item; endclass'
        result = fix_subscriber_vif_refs(subscriber, seq_item)
        # Already has build_phase — should not inject another
        assert result.count('function void build_phase') == 1


    def test_loopback_applied(self):
        components = {
            "driver": "vif.rx_i <= 0;\nvif.data <= 1;",
        }
        result = apply_post_generation_fixups(
            components,
            loopback_targets={"rx_i"},
        )
        assert "rx_i" not in result["driver"]
        assert "data" in result["driver"]
