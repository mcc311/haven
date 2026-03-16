"""Post-generation SystemVerilog fixups — deterministic regex sweeps.

Collected from task_graph.py into a single dispatcher. Each fixup is
idempotent and safe to run on any component code.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)


# ── Fixup registry ────────────────────────────────────────────


def apply_post_generation_fixups(
    components: dict[str, str],
    *,
    seq_item_code: str = "",
    seq_item_fields: list[dict] | None = None,
    loopback_targets: set[str] | None = None,
    rtl_files: list[str] | None = None,
    module_name: str = "",
    clock_port: str = "clk",
    reset_name: str = "rst_n",
) -> dict[str, str]:
    """Apply all post-Phase-3 fixups to generated components.

    Centralises the scattered fixup calls that were in node_testbench_gen.
    Each fixup is applied to the relevant component types only.
    """
    components = dict(components)  # don't mutate caller's dict

    # 1. Subscriber: fix vif refs in covergroups, validate enum bins, cap bins
    for key in list(components):
        if key == "subscriber" or key.endswith("__subscriber"):
            if seq_item_code:
                components[key] = fix_subscriber_vif_refs(components[key], seq_item_code)
                components[key] = fix_invalid_enum_bins(components[key], seq_item_code)
            components[key] = fix_excessive_bins(components[key])

    # 2. Seq_item: ensure all blueprint is_rand fields have rand qualifier,
    #    promote handshake signals, fix dynamic arrays
    for key in list(components):
        if key == "seq_item" or key.endswith("__seq_item"):
            if seq_item_fields:
                components[key] = fix_seq_item_missing_rand(components[key], seq_item_fields)
            components[key] = _promote_input_handshake_to_rand(components[key])
            components[key] = fix_dynamic_array_to_fixed(components[key])

    # 3. Driver: fix WB ACK handshake
    for key in list(components):
        if key == "driver" or key.endswith("__driver"):
            components[key] = fix_wb_driver_ack(components[key])

    # 4. Driver: remove loopback drives
    if loopback_targets:
        for key in list(components):
            if key == "driver" or key.endswith("__driver"):
                components[key] = remove_loopback_drives(
                    components[key], loopback_targets,
                )

    # 5. Top: inject missing clock ports + reactive memory
    if "top" in components and rtl_files and module_name:
        components["top"] = inject_missing_clock_ports(
            components["top"], rtl_files, module_name, clock_port, reset_name,
        )
        components["top"] = inject_reactive_memory(components["top"])

    return components


# ── Individual fixups ──────────────────────────────────────────


def _promote_input_handshake_to_rand(seq_item_code: str) -> str:
    """Promote non-rand DUT input handshake signals (e.g. in_ready, valid) to rand.

    LLM sometimes declares DUT input control signals as plain ``bit`` instead of
    ``rand bit``, which means they default to 0 and the driver never asserts them.
    This fixup finds 1-bit non-rand fields whose names match common handshake
    patterns and promotes them to ``rand``.
    """
    patterns = (
        "in_ready", "data_valid", "valid_in", "start", "enable",
        "wr_en", "rd_en", "req",
    )
    lines = seq_item_code.split("\n")
    changed = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        # Match: "bit  <name>;" (non-rand, 1-bit)
        m = re.match(r'^(bit\s+)(\w+)\s*;', stripped)
        if not m:
            continue
        field_name = m.group(2)
        if any(field_name == p or field_name.endswith(f"_{p}") for p in patterns):
            # Promote to rand
            indent = line[: len(line) - len(line.lstrip())]
            lines[i] = f"{indent}rand bit {field_name};"
            changed = True
    if changed:
        log.info("Promoted non-rand input handshake signal(s) to rand in seq_item.")
    return "\n".join(lines)


def fix_seq_item_missing_rand(
    seq_item_code: str,
    seq_item_fields: list[dict],
) -> str:
    """Ensure all blueprint fields marked ``is_rand: True`` have the ``rand`` qualifier.

    The LLM sometimes generates ``bit in_ready`` instead of ``rand bit in_ready``
    even when the blueprint specifies the field as randomisable.  This fixup
    scans the class body and adds the missing ``rand`` keyword for each such field.
    """
    # Build set of field names that must be rand
    rand_names: set[str] = set()
    for f in seq_item_fields:
        if f.get("is_rand", False):
            rand_names.add(f["name"])

    if not rand_names:
        return seq_item_code

    # Only fix inside class body (between "class ... extends" and "endclass")
    class_start = re.search(r'\bclass\b.*\bextends\b', seq_item_code)
    class_end_match = re.search(r'\bendclass\b', seq_item_code)
    if not class_start or not class_end_match:
        return seq_item_code

    body_start = class_start.end()
    body_end = class_end_match.start()

    prefix = seq_item_code[:body_start]
    body = seq_item_code[body_start:body_end]
    suffix = seq_item_code[body_end:]

    # Match non-rand field declarations: "<type> [width] <name> ;"
    # but NOT lines already starting with "rand"
    fixed_names: list[str] = []
    def _add_rand(m: re.Match) -> str:
        indent = m.group(1)
        type_and_rest = m.group(2)
        name = m.group(3)
        tail = m.group(4)
        if name in rand_names:
            fixed_names.append(name)
            return f"{indent}rand {type_and_rest}{name}{tail}"
        return m.group(0)

    # Pattern: optional indent, NOT preceded by "rand ", then type (with optional width), field name, semicolon
    # Negative lookbehind for "rand " to avoid double-adding
    body = re.sub(
        r'^(\s+)(?!rand\s)((?:\w+\s+)?(?:\w+\s+)?(?:\[.*?\]\s+)?)(\w+)(\s*(?:\[.*?\])?\s*;)',
        _add_rand,
        body,
        flags=re.MULTILINE,
    )

    if fixed_names:
        log.info(
            "[Fixup] Added missing 'rand' qualifier to seq_item fields: %s",
            ", ".join(sorted(set(fixed_names))),
        )

    return prefix + body + suffix


def fix_dynamic_array_to_fixed(seq_item_code: str) -> str:
    """Convert dynamic arrays to fixed-size when a size constraint exists.

    LLM sometimes declares ``rand byte unsigned data[];`` with a constraint
    ``data.size() == N``. Dynamic arrays cause ICTA errors when sequences
    assign literal values (``txn.data = '{...}``). Converting to fixed-size
    ``data[N]`` avoids this while preserving semantics.
    """
    # Find size constraints: field.size() == N
    size_constraints: dict[str, int] = {}
    for m in re.finditer(r'(\w+)\.size\(\)\s*==\s*(\d+)', seq_item_code):
        size_constraints[m.group(1)] = int(m.group(2))

    if not size_constraints:
        return seq_item_code

    lines = seq_item_code.split("\n")
    changed = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        # Match: rand <type> <name>[]; or <type> <name>[];
        m = re.match(
            r'^((?:rand\s+)?(?:\w+\s+)*?\w+)\s+(\w+)\s*\[\s*\]\s*;',
            stripped,
        )
        if not m:
            continue
        field_name = m.group(2)
        if field_name in size_constraints:
            size = size_constraints[field_name]
            indent = line[: len(line) - len(line.lstrip())]
            lines[i] = f"{indent}{m.group(1)} {field_name}[{size}];"
            changed = True
            log.info(
                "[Fixup] Converted dynamic array '%s[]' to fixed-size '%s[%d]'.",
                field_name, field_name, size,
            )
    if not changed:
        return seq_item_code

    # Also remove the now-redundant size constraint
    result = "\n".join(lines)
    for field_name, size in size_constraints.items():
        # Remove constraint line: field.size() == N;
        result = re.sub(
            rf'^\s*{re.escape(field_name)}\.size\(\)\s*==\s*{size}\s*;\s*\n',
            '',
            result,
            flags=re.MULTILINE,
        )
    return result


def fix_wb_driver_ack(driver_code: str) -> str:
    """Fix WB drivers that don't wait for ack_o before deasserting cyc/stb."""
    if not re.search(r'cyc_i\s*<=\s*1', driver_code):
        return driver_code
    if re.search(r'while\s*\(\s*!.*ack_o\s*\)|do\s+@.*while\s*\(\s*!.*ack_o', driver_code):
        return driver_code

    clk_match = re.search(r'@\(posedge\s+vif\.(\w+)\)', driver_code)
    if not clk_match:
        return driver_code
    clk_name = clk_match.group(1)

    ack_match = re.search(r'vif\.(\w*ack\w*)', driver_code)
    ack_name = ack_match.group(1) if ack_match else "wb_ack_o"

    rdata_match = re.search(r'vif\.(wb_dat_o|dat_o|rdata|read_data)', driver_code)
    rdata_name = rdata_match.group(1) if rdata_match else None

    pattern = re.compile(
        r'(vif\.\w*we\w*\s*<=\s*item\.\w+\s*;'
        r'[^@]*?)'
        r'(\s*//[^\n]*\n)?'
        r'(\s*@\(posedge\s+vif\.\w+\)\s*;)'
        r'(\s*(?:drive_idle|vif\.\w*cyc\w*\s*<=\s*1\'b0))',
        re.DOTALL,
    )

    def replacement(m):
        pre = m.group(1)
        comment = m.group(2) or ""
        deassert = m.group(4)

        ack_wait = f"""
    // Wait for ACK from slave (auto-fixed)
    @(posedge vif.{clk_name});
    while (!vif.{ack_name}) begin
      @(posedge vif.{clk_name});
    end"""
        if rdata_name:
            ack_wait += f"""
    // Capture read data
    item.{rdata_name} = vif.{rdata_name};"""
        ack_wait += f"""
    // Return to idle
    @(posedge vif.{clk_name});"""
        return pre + comment + ack_wait + deassert

    new_code = pattern.sub(replacement, driver_code)
    if new_code != driver_code:
        log.info("[Fixup] Fixed WB driver: injected ACK wait loop")
    return new_code


def inject_missing_clock_ports(
    top_code: str,
    rtl_files: list[str],
    module_name: str,
    primary_clock: str,
    reset_name: str,
) -> str:
    """Scan RTL for clock input ports missing from top module and inject them."""
    dut_file = None
    for f in rtl_files:
        try:
            content = Path(f).read_text(errors="ignore")
            if re.search(rf'\bmodule\s+{re.escape(module_name)}\b', content):
                dut_file = f
                break
        except OSError:
            continue

    if not dut_file:
        return top_code

    content = Path(dut_file).read_text(errors="ignore")

    rtl_clk_ports = set()
    for m in re.finditer(r'\binput\s+(?:\w+\s+)?(?:\[.*?\]\s*)?(\w*clk\w*)', content, re.I):
        port = m.group(1)
        if port != primary_clock and port != reset_name:
            rtl_clk_ports.add(port)

    if not rtl_clk_ports:
        return top_code

    missing = set()
    for port in rtl_clk_ports:
        if f".{port}(" not in top_code:
            missing.add(port)

    if not missing:
        return top_code

    injection = ""
    for port in sorted(missing):
        injection += f"    .{port}(clk),\n"

    pattern = re.compile(
        rf'(\.{re.escape(reset_name)}\({re.escape(reset_name)}\),\n)',
    )
    new_code = pattern.sub(r'\1' + injection, top_code, count=1)

    if new_code != top_code:
        log.info("[Fixup] Injected missing clock ports into top.sv: %s", missing)
    return new_code


def inject_reactive_memory(top_code: str) -> str:
    """Inject a reactive WB memory model for DMA master ports."""
    cyc_match = re.search(r'vif\.(\w*m_wb_cyc_o\w*)', top_code)
    stb_match = re.search(r'vif\.(\w*m_wb_stb_o\w*)', top_code)

    if not cyc_match or not stb_match:
        return top_code

    cyc_sig = cyc_match.group(1)
    stb_sig = stb_match.group(1)

    ack_match = re.search(r'vif\.(\w*m_wb_ack_i\w*)', top_code)
    dat_i_match = re.search(r'vif\.(\w*m_wb_dat_i\w*)', top_code)
    dat_o_match = re.search(r'vif\.(\w*m_wb_dat_o\w*)', top_code)
    adr_match = re.search(r'vif\.(\w*m_wb_adr_o\w*)', top_code)
    we_match = re.search(r'vif\.(\w*m_wb_we_o\w*)', top_code)

    if not ack_match:
        return top_code

    ack_sig = ack_match.group(1)
    dat_i_sig = dat_i_match.group(1) if dat_i_match else None
    dat_o_sig = dat_o_match.group(1) if dat_o_match else None
    adr_sig = adr_match.group(1) if adr_match else None
    we_sig = we_match.group(1) if we_match else None

    mem_block = "\n  // Reactive memory model for DMA master port (auto-injected)\n"
    mem_block += "  logic [31:0] _dma_mem [0:8191];\n"
    mem_block += "  always @(posedge clk) begin\n"
    mem_block += f"    if (vif.{cyc_sig} && vif.{stb_sig}) begin\n"
    mem_block += f"      vif.{ack_sig} <= 1'b1;\n"
    if we_sig and dat_o_sig and adr_sig:
        mem_block += f"      if (vif.{we_sig})\n"
        mem_block += f"        _dma_mem[vif.{adr_sig}[14:2]] <= vif.{dat_o_sig};\n"
    if dat_i_sig and adr_sig:
        if we_sig:
            mem_block += "      else\n"
            mem_block += f"        vif.{dat_i_sig} <= _dma_mem[vif.{adr_sig}[14:2]];\n"
        else:
            mem_block += f"      vif.{dat_i_sig} <= _dma_mem[vif.{adr_sig}[14:2]];\n"
    mem_block += "    end else begin\n"
    mem_block += f"      vif.{ack_sig} <= 1'b0;\n"
    mem_block += "    end\n"
    mem_block += "  end\n"

    err_match = re.search(r'vif\.(\w*m_wb_err_i\w*)', top_code)
    if err_match:
        mem_block += f"  assign vif.{err_match.group(1)} = 1'b0;\n"

    insertion_point = "  // UVM config"
    if insertion_point in top_code:
        top_code = top_code.replace(insertion_point, mem_block + "\n" + insertion_point)
        log.info("[Fixup] Injected reactive memory model for DMA master port")

    return top_code


def remove_loopback_drives(driver_code: str, loopback_targets: set[str]) -> str:
    """Remove driver lines that drive loopback target signals."""
    lines = driver_code.split("\n")
    new_lines = []
    removed = False
    for line in lines:
        skip = False
        for target in loopback_targets:
            if re.search(rf'vif\.{re.escape(target)}\s*<=', line):
                skip = True
                removed = True
                break
        if not skip:
            new_lines.append(line)
    if removed:
        log.info("[Fixup] Removed driver lines for loopback signals: %s", loopback_targets)
    return "\n".join(new_lines)


# ── Subscriber fixups ──────────────────────────────────────────


def fix_subscriber_vif_refs(subscriber_code: str, seq_item_code: str) -> str:
    """Replace vif.XXX refs in covergroups with txn.XXX when field exists in seq_item.

    LLM-generated subscribers sometimes reference ``vif.signal_name`` in
    coverpoints but never assign ``vif`` from config_db, causing a null-
    pointer crash at runtime.  If the same signal exists as a seq_item field,
    redirect to ``txn.signal_name`` which is always valid.

    For remaining vif refs that have no seq_item match, inject a
    ``build_phase`` with ``uvm_config_db#(virtual ...)::get`` so the vif
    is at least initialised (prevents null-pointer crash).
    """
    # Extract seq_item field names
    seq_fields = set(re.findall(r'\b(?:rand\s+)?(?:bit|logic|int|shortint|byte)\s+'
                                r'(?:\[.*?\]\s+)?(\w+)\s*;', seq_item_code))

    # Find vif.XXX references inside covergroup blocks
    vif_refs = set(re.findall(r'\bvif\.(\w+)', subscriber_code))
    fixable = vif_refs & seq_fields

    new_code = subscriber_code
    for field in fixable:
        new_code = re.sub(rf'\bvif\.{re.escape(field)}\b', f'txn.{field}', new_code)

    if new_code != subscriber_code:
        log.info("[Fixup] Replaced vif refs with txn refs in subscriber: %s",
                 ", ".join(sorted(fixable)))

    # Check for remaining vif refs that couldn't be replaced
    remaining_vif_refs = set(re.findall(r'\bvif\.(\w+)', new_code))
    if remaining_vif_refs:
        # Subscriber still needs vif — inject build_phase config_db get
        new_code = _inject_subscriber_vif_get(new_code)

    return new_code


def _inject_subscriber_vif_get(subscriber_code: str) -> str:
    """Inject build_phase with uvm_config_db get for vif in subscriber.

    Only injects if the subscriber declares ``virtual ... vif`` but has
    no ``build_phase`` that calls ``config_db.*get``.
    """
    # Already has a build_phase with config_db get — skip
    if re.search(r'function\s+void\s+build_phase.*config_db', subscriber_code, re.DOTALL):
        return subscriber_code

    # Must have a vif declaration
    vif_decl = re.search(r'virtual\s+(\w+)\s+vif\s*;', subscriber_code)
    if not vif_decl:
        return subscriber_code

    if_type = vif_decl.group(1)

    build_phase = (
        f'\n  function void build_phase(uvm_phase phase);\n'
        f'    super.build_phase(phase);\n'
        f'    if (!uvm_config_db#(virtual {if_type})::get(this, "", "vif", vif))\n'
        f'      `uvm_fatal(get_type_name(), "Failed to get vif from config_db")\n'
        f'  endfunction\n'
    )

    # Insert after constructor (function new ... endfunction)
    m = re.search(r'(function\s+new\b.*?endfunction)', subscriber_code, re.DOTALL)
    if m:
        insert_pos = m.end()
        new_code = subscriber_code[:insert_pos] + build_phase + subscriber_code[insert_pos:]
        log.info("[Fixup] Injected build_phase config_db get for vif in subscriber")
        return new_code

    return subscriber_code


def _parse_enum_members(seq_item_code: str) -> dict[str, list[str]]:
    """Parse ``typedef enum`` declarations from seq_item code."""
    enums: dict[str, list[str]] = {}
    all_members: list[str] = []

    for m in re.finditer(
        r'typedef\s+enum\s+[^{]*\{([^}]+)\}\s*(\w+)\s*;',
        seq_item_code,
    ):
        body = m.group(1)
        type_name = m.group(2)
        members: list[str] = []
        for item in body.split(","):
            name = item.strip().split("=")[0].strip()
            if name and re.match(r'\w+$', name):
                members.append(name)
        if members:
            enums[type_name] = members
            all_members.extend(members)

    enums["_all"] = all_members
    return enums


def fix_invalid_enum_bins(subscriber_code: str, seq_item_code: str) -> str:
    """Remove coverpoint bins that reference values outside their enum's range."""
    enums = _parse_enum_members(seq_item_code)
    if not enums.get("_all"):
        return subscriber_code

    field_to_enum: dict[str, list[str]] = {}
    for m in re.finditer(r'(?:rand\s+)?(\w+)\s+(\w+)\s*;', seq_item_code):
        type_name = m.group(1)
        field_name = m.group(2)
        if type_name in enums:
            field_to_enum[field_name] = enums[type_name]

    if not field_to_enum:
        return subscriber_code

    lines = subscriber_code.splitlines()
    result: list[str] = []
    removed = 0
    current_enum_members: list[str] | None = None

    for line in lines:
        stripped = line.strip()

        cp_match = re.match(r'\w+\s*:\s*coverpoint\s+\w+\.(\w+)', stripped)
        if cp_match:
            field = cp_match.group(1)
            current_enum_members = field_to_enum.get(field)
            result.append(line)
            continue

        if stripped == "}" or stripped == "};":
            current_enum_members = None
            result.append(line)
            continue

        if current_enum_members is not None and stripped.startswith("bins "):
            val_match = re.search(r'=\s*\{([^}]+)\}', stripped)
            if val_match:
                val_body = val_match.group(1).strip()

                lit_match = re.match(r"(\d+)'[dhb](\w+)$", val_body)
                if lit_match:
                    val_str = lit_match.group(2)
                    try:
                        val = int(val_str, 16 if "'h" in val_body else
                                  (2 if "'b" in val_body else 10))
                    except ValueError:
                        val = -1
                    num_members = len(current_enum_members)
                    if val >= num_members:
                        log.info("[Fixup] Removed invalid bin: %s (value %d >= %d members)",
                                 stripped.strip(), val, num_members)
                        removed += 1
                        continue

                qual_match = re.match(r'\w+::(\w+)$', val_body)
                if qual_match:
                    member_name = qual_match.group(1)
                    if member_name not in current_enum_members:
                        log.info("[Fixup] Removed invalid bin: %s ('%s' not in enum)",
                                 stripped.strip(), member_name)
                        removed += 1
                        continue

                bare_match = re.match(r'(\w+)$', val_body)
                if bare_match:
                    member_name = bare_match.group(1)
                    if (member_name not in current_enum_members
                            and not re.match(r'\d', member_name)):
                        log.info("[Fixup] Removed invalid bin: %s ('%s' not in enum)",
                                 stripped.strip(), member_name)
                        removed += 1
                        continue

        result.append(line)

    if removed:
        log.info("[Fixup] Removed %d invalid enum bins from subscriber.", removed)

    return "\n".join(result)


def fix_excessive_bins(subscriber_code: str, max_bins: int = 64) -> str:
    """Replace coverpoints with too many explicit bins with auto_bin_max."""
    lines = subscriber_code.splitlines()
    result: list[str] = []
    cp_buf: list[str] = []
    cp_indent = ""
    in_cp = False
    brace_depth = 0
    bins_count = 0
    replaced = 0

    for line in lines:
        stripped = line.strip()

        if not in_cp:
            if re.match(r'\w+\s*:\s*coverpoint\s+', stripped) and "{" in stripped:
                in_cp = True
                brace_depth = stripped.count("{") - stripped.count("}")
                bins_count = 0
                cp_buf = [line]
                cp_indent = re.match(r'(\s*)', line).group(1)
                if "bins " in stripped or "bins\t" in stripped:
                    bins_count += 1
                continue
            result.append(line)
        else:
            cp_buf.append(line)
            brace_depth += stripped.count("{") - stripped.count("}")
            if "bins " in stripped or "bins\t" in stripped:
                bins_count += 1

            if brace_depth <= 0:
                in_cp = False
                if bins_count > max_bins:
                    log.info("[Fixup] Coverpoint with %d bins (>%d) → auto_bin_max = %d",
                             bins_count, max_bins, max_bins)
                    result.append(cp_buf[0])
                    result.append(f"{cp_indent}    option.auto_bin_max = {max_bins};")
                    result.append(cp_buf[-1])
                    replaced += 1
                else:
                    result.extend(cp_buf)

    if in_cp:
        result.extend(cp_buf)

    if replaced:
        log.info("[Fixup] Replaced %d excessive-bin coverpoints in subscriber.", replaced)

    return "\n".join(result)


def qualify_bare_enums(
    sequences: list[str], seq_item_code: str, module_name: str,
) -> list[str]:
    """Qualify bare enum member references in sequences with seq_item class prefix."""
    enums = _parse_enum_members(seq_item_code)
    all_members = enums.get("_all", [])
    if not all_members:
        return sequences

    prefix = f"{module_name}_seq_item::"
    fixed_count = 0

    result: list[str] = []
    for seq in sequences:
        new_seq = seq
        for member in all_members:
            pattern = r'(?<!\w)(?<!::)' + re.escape(member) + r'(?!\w)'
            if re.search(pattern, new_seq):
                new_seq = re.sub(pattern, prefix + member, new_seq)
        if new_seq != seq:
            fixed_count += 1
        result.append(new_seq)

    if fixed_count:
        log.info("[Fixup] Qualified bare enum refs in %d/%d sequences (prefix: %s).",
                 fixed_count, len(sequences), prefix)

    return result
