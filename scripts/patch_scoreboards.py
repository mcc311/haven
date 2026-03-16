#!/usr/bin/env python3
"""Patch existing HAVEN output dirs with new register-level ref models.

Updates scoreboard, seq_item, and pkg files to use the new dpi_call
with write/read/predictable pattern and check_outputs comparison.
"""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DESIGNS = {
    "spi": {
        "output_dir": "20260311_003355_spi_top",
        "module_name": "spi_top",
        "exp_field": "exp_dat_o",
        "check_output": "dat_o",
        "check_width": 8,
        "we_field": "we_i",
        "addr_field": "adr_i",
        "data_field": "dat_i",
        "read_data_field": "dat_o",
        "dpi_imports": [
            'import "DPI-C" function void spi_ref_write(input int addr, input int data);',
            'import "DPI-C" function int spi_ref_read(input int addr);',
            'import "DPI-C" function int spi_ref_predictable(input int addr);',
            'import "DPI-C" function void spi_ref_reset();',
        ],
        "dpi_call": (
            "if (txn.we_i) begin "
            "spi_ref_write(txn.adr_i, txn.dat_i); "
            "txn.exp_dat_o = txn.dat_o; "
            "end else if (spi_ref_predictable(txn.adr_i)) "
            "txn.exp_dat_o = spi_ref_read(txn.adr_i); "
            "else txn.exp_dat_o = txn.dat_o;"
        ),
        "old_dpi_imports": [
            'import "DPI-C" function int spi_ref_rx(input int miso_byte);',
        ],
    },
    "i2c": {
        "output_dir": "20260311_003355_i2c_master_top",
        "module_name": "i2c_master_top",
        "exp_field": "exp_wb_dat_o",
        "check_output": "wb_dat_o",
        "check_width": 8,
        "we_field": "wb_we_i",
        "addr_field": "wb_adr_i",
        "data_field": "wb_dat_i",
        "read_data_field": "wb_dat_o",
        "dpi_imports": [
            'import "DPI-C" function void i2c_ref_write(input int addr, input int data);',
            'import "DPI-C" function int i2c_ref_read(input int addr);',
            'import "DPI-C" function int i2c_ref_predictable(input int addr);',
            'import "DPI-C" function void i2c_ref_reset();',
        ],
        "dpi_call": (
            "if (txn.wb_we_i) begin "
            "i2c_ref_write(txn.wb_adr_i, txn.wb_dat_i); "
            "txn.exp_wb_dat_o = txn.wb_dat_o; "
            "end else if (i2c_ref_predictable(txn.wb_adr_i)) "
            "txn.exp_wb_dat_o = i2c_ref_read(txn.wb_adr_i); "
            "else txn.exp_wb_dat_o = txn.wb_dat_o;"
        ),
        "old_dpi_imports": [
            'import "DPI-C" function int i2c_ref_check_read(input int slave_data);',
            'import "DPI-C" function int i2c_ref_check_write(input int txr_data);',
        ],
    },
    "uart": {
        "output_dir": "20260311_003354_uart_top",
        "module_name": "uart_top",
        "exp_field": "exp_wb_dat_o",
        "check_output": "wb_dat_o",
        "check_width": 8,
        "we_field": "wb_we_i",
        "addr_field": "wb_adr_i",
        "data_field": "wb_dat_i",
        "read_data_field": "wb_dat_o",
        "dpi_imports": [
            'import "DPI-C" function void uart_ref_write(input int addr, input int data);',
            'import "DPI-C" function int uart_ref_read(input int addr);',
            'import "DPI-C" function int uart_ref_predictable(input int addr);',
            'import "DPI-C" function void uart_ref_reset();',
        ],
        "dpi_call": (
            "if (txn.wb_we_i) begin "
            "uart_ref_write(txn.wb_adr_i, txn.wb_dat_i); "
            "txn.exp_wb_dat_o = txn.wb_dat_o; "
            "end else if (uart_ref_predictable(txn.wb_adr_i)) "
            "txn.exp_wb_dat_o = uart_ref_read(txn.wb_adr_i); "
            "else txn.exp_wb_dat_o = txn.wb_dat_o;"
        ),
        "old_dpi_imports": [
            'import "DPI-C" function int uart_ref_check_tx(input int thr_data);',
        ],
    },
    "ethmac": {
        "output_dir": "20260311_001653_ethmac",
        "module_name": "ethmac",
        "exp_field": "exp_wb_dat_o",
        "check_output": "wb_dat_o",
        "check_width": 32,
        "we_field": "wb_we_i",
        "addr_field": "wb_adr_i",
        "data_field": "wb_dat_i",
        "read_data_field": "wb_dat_o",
        "dpi_imports": [
            'import "DPI-C" function void ethmac_ref_write(input int addr, input int data);',
            'import "DPI-C" function int ethmac_ref_read(input int addr);',
            'import "DPI-C" function int ethmac_ref_predictable(input int addr);',
            'import "DPI-C" function void ethmac_ref_reset();',
            'import "DPI-C" function int unsigned eth_crc32(input byte unsigned data[], input int len);',
            'import "DPI-C" function int eth_check_frame(input byte unsigned frame[], input int len);',
        ],
        "dpi_call": (
            "if (txn.wb_we_i) begin "
            "ethmac_ref_write(txn.wb_adr_i, txn.wb_dat_i); "
            "txn.exp_wb_dat_o = txn.wb_dat_o; "
            "end else if (ethmac_ref_predictable(txn.wb_adr_i)) "
            "txn.exp_wb_dat_o = ethmac_ref_read(txn.wb_adr_i); "
            "else txn.exp_wb_dat_o = txn.wb_dat_o;"
        ),
        "old_dpi_imports": [
            'import "DPI-C" function int unsigned eth_crc32(input byte unsigned data[], input int len);',
            'import "DPI-C" function int eth_check_frame(input byte unsigned frame[], input int len);',
        ],
    },
}


def patch_seq_item(path: Path, exp_field: str, width: int) -> bool:
    """Add exp_<output> field to seq_item if missing."""
    code = path.read_text()
    if exp_field in code:
        print(f"  seq_item: {exp_field} already present")
        return False

    # Insert before endclass
    field_decl = f"  logic [{width-1}:0] {exp_field};\n"
    code = code.replace("endclass", field_decl + "endclass")
    path.write_text(code)
    print(f"  seq_item: added {exp_field}")
    return True


def patch_scoreboard(path: Path, cfg: dict) -> bool:
    """Replace dpi_call and add comparison logic in scoreboard."""
    code = path.read_text()

    # Find check_transaction function
    m = re.search(r'(function void check_transaction\(.*?\);.*?endfunction)', code, re.DOTALL)
    if not m:
        print(f"  scoreboard: check_transaction not found!")
        return False

    mn = cfg["module_name"]
    exp = cfg["exp_field"]
    out = cfg["check_output"]
    dpi = cfg["dpi_call"]

    new_func = f"""function void check_transaction({mn}_seq_item txn);
    total_count++;
    {dpi}
    if (txn.{out} !== txn.{exp}) begin
      `uvm_error("SCOREBOARD", $sformatf("MISMATCH on {out}: actual=0x%0h expected=0x%0h", txn.{out}, txn.{exp}))
      fail_count++;
      return;
    end
    pass_count++;
  endfunction"""

    code = code[:m.start()] + new_func + code[m.end():]
    path.write_text(code)
    print(f"  scoreboard: patched check_transaction with {exp} comparison")
    return True


def patch_pkg(path: Path, cfg: dict) -> bool:
    """Update DPI imports in pkg file."""
    code = path.read_text()

    # Remove old DPI imports
    for old_imp in cfg.get("old_dpi_imports", []):
        code = code.replace("  " + old_imp + "\n", "")
        code = code.replace(old_imp + "\n", "")

    # Add new DPI imports after the `include "uvm_macros.svh" line
    new_imports = "\n".join(f"  {imp}" for imp in cfg["dpi_imports"])

    if cfg["dpi_imports"][0] in code:
        print(f"  pkg: new DPI imports already present")
        return False

    # Insert after `include "uvm_macros.svh"
    anchor = '`include "uvm_macros.svh"'
    if anchor in code:
        code = code.replace(anchor, anchor + "\n" + new_imports)
    else:
        # Fallback: insert after package declaration
        code = re.sub(
            r'(package \w+;)',
            r'\1\n' + new_imports,
            code,
        )

    path.write_text(code)
    print(f"  pkg: updated DPI imports ({len(cfg['dpi_imports'])} functions)")
    return True


def patch_filelist(final_dir: Path, cfg: dict) -> bool:
    """Update filelist to use new C ref model file."""
    flist_files = list(final_dir.glob("*_filelist.f")) or list(final_dir.glob("*.f"))
    if not flist_files:
        print("  filelist: not found!")
        return False

    flist = flist_files[0]
    code = flist.read_text()

    # Load haven.json to get c_file path
    design_map = {"spi_top": "spi", "i2c_master_top": "i2c", "uart_top": "uart", "ethmac": "ethmac"}
    design_name = design_map.get(cfg["module_name"], cfg["module_name"])
    haven_json = REPO / "hdl" / design_name / "haven.json"
    if haven_json.exists():
        hcfg = json.loads(haven_json.read_text())
        c_file = hcfg.get("ref_model", {}).get("c_file", "")
        if c_file and c_file not in code:
            # Check if there's already a .c file reference
            old_c = re.search(r'\S+\.c\b', code)
            if old_c:
                code = code.replace(old_c.group(), c_file)
            else:
                code = code.rstrip() + f"\n{c_file}\n"
            flist.write_text(code)
            print(f"  filelist: updated C file reference")
            return True

    print(f"  filelist: no change needed")
    return False


def main():
    designs = sys.argv[1:] if len(sys.argv) > 1 else list(DESIGNS.keys())

    for design in designs:
        if design not in DESIGNS:
            print(f"Unknown design: {design}")
            continue

        cfg = DESIGNS[design]
        output_dir = REPO / "output" / cfg["output_dir"]
        final_dir = output_dir / "final"

        if not final_dir.exists():
            print(f"\n{design}: final/ not found at {output_dir}")
            continue

        print(f"\n{'='*50}")
        print(f"Patching {design} ({cfg['module_name']})")
        print(f"  Output: {output_dir.name}")
        print(f"{'='*50}")

        mn = cfg["module_name"]

        # 1. Patch seq_item
        seq_item = final_dir / f"{mn}_seq_item.sv"
        if seq_item.exists():
            patch_seq_item(seq_item, cfg["exp_field"], cfg["check_width"])

        # 2. Patch scoreboard
        scoreboard = final_dir / f"{mn}_scoreboard.sv"
        if scoreboard.exists():
            patch_scoreboard(scoreboard, cfg)

        # 3. Patch pkg
        pkg = final_dir / f"{mn}_pkg.sv"
        if pkg.exists():
            patch_pkg(pkg, cfg)

        # 4. Update filelist
        patch_filelist(final_dir, cfg)

    print(f"\nDone! Testbenches patched for: {', '.join(designs)}")


if __name__ == "__main__":
    main()
