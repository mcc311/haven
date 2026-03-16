#!/usr/bin/env python3
"""Generate Verilog mutations for mutation testing.

Creates operator, constant, and condition mutations in RTL designs,
saving each to hdl/{design}/mutations/ with a manifest.json.

Usage:
    python scripts/generate_mutations.py hdl/alu
    python scripts/generate_mutations.py hdl/alu hdl/aes hdl/spi
    python scripts/generate_mutations.py --all
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, asdict
from pathlib import Path

# Mutation operators: (pattern, replacement, description, mutation_type)
# Each yields one or more mutations per match.

# Binary operator swaps
_OPERATOR_MUTATIONS: list[tuple[str, str, str]] = [
    (r"\+", "-", "add→sub"),
    (r"-", "+", "sub→add"),
    (r"&(?!&)", "|", "AND→OR"),
    (r"\|(?!\|)", "&", "OR→AND"),
    (r"\^", "&", "XOR→AND"),
    (r"<<", ">>", "SLL→SRL"),
    (r">>", "<<", "SRL→SLL"),
]

# Comparison operator swaps
_COMPARISON_MUTATIONS: list[tuple[str, str, str]] = [
    (r"==", "!=", "eq→neq"),
    (r"!=", "==", "neq→eq"),
    (r">=", "<", "gte→lt"),
    (r"<=", ">", "lte→gt"),
]

# Constant mutations
_CONSTANT_MUTATIONS: list[tuple[str, str, str]] = [
    (r"1'b0", "1'b1", "const_0→1"),
    (r"1'b1", "1'b0", "const_1→0"),
    (r"32'h0\b", "32'hFFFFFFFF", "const_zero→all_ones"),
]


@dataclass
class Mutation:
    """A single mutation applied to a Verilog file."""
    id: str
    file: str
    line: int
    original: str
    mutated: str
    type: str  # "operator" | "comparison" | "constant" | "condition"
    description: str


def _skip_line(line: str) -> bool:
    """Return True if this line should not be mutated."""
    stripped = line.strip()
    # Skip comments, blank lines, module/endmodule, wire/reg declarations
    if not stripped:
        return True
    if stripped.startswith("//"):
        return True
    if stripped.startswith("/*") or stripped.startswith("*"):
        return True
    if re.match(r"\s*(module|endmodule|input|output|inout|parameter|localparam)\b", stripped):
        return True
    # Skip `timescale, `include, `define
    if stripped.startswith("`"):
        return True
    return False


def _is_in_always_or_assign(lines: list[str], line_idx: int) -> bool:
    """Check if a line is inside an always block or assign statement (functional code)."""
    line = lines[line_idx].strip()
    # Direct assign statement
    if line.startswith("assign "):
        return True
    # Inside always block: scan backwards for always keyword
    for i in range(line_idx, max(line_idx - 50, -1), -1):
        if re.match(r"\s*always\b", lines[i]):
            return True
        if re.match(r"\s*(module|endmodule)\b", lines[i]):
            return False
    return False


def generate_mutations(rtl_path: Path, max_mutations: int = 25) -> list[Mutation]:
    """Generate mutations for a single Verilog file.

    Returns up to max_mutations mutations, prioritizing diversity across
    mutation types and locations.
    """
    try:
        code = rtl_path.read_text()
    except UnicodeDecodeError:
        code = rtl_path.read_text(encoding="latin-1")
    lines = code.splitlines()
    fname = rtl_path.name

    candidates: list[Mutation] = []
    mut_id = 0

    for line_idx, line in enumerate(lines):
        if _skip_line(line):
            continue
        if not _is_in_always_or_assign(lines, line_idx):
            continue

        stripped = line.strip()

        # Operator mutations
        for pattern, replacement, desc in _OPERATOR_MUTATIONS:
            # Only match operators in expressions, not in comments
            for m in re.finditer(pattern, stripped):
                # Avoid matching inside string literals or numbers
                before = stripped[:m.start()]
                if before.count('"') % 2 == 1:
                    continue
                mutated_line = stripped[:m.start()] + replacement + stripped[m.end():]
                if mutated_line != stripped:
                    candidates.append(Mutation(
                        id=f"M{mut_id:03d}",
                        file=fname,
                        line=line_idx + 1,
                        original=stripped,
                        mutated=mutated_line,
                        type="operator",
                        description=desc,
                    ))
                    mut_id += 1
                    break  # One mutation per pattern per line

        # Comparison mutations
        for pattern, replacement, desc in _COMPARISON_MUTATIONS:
            for m in re.finditer(pattern, stripped):
                mutated_line = stripped[:m.start()] + replacement + stripped[m.end():]
                if mutated_line != stripped:
                    candidates.append(Mutation(
                        id=f"M{mut_id:03d}",
                        file=fname,
                        line=line_idx + 1,
                        original=stripped,
                        mutated=mutated_line,
                        type="comparison",
                        description=desc,
                    ))
                    mut_id += 1
                    break

        # Constant mutations
        for pattern, replacement, desc in _CONSTANT_MUTATIONS:
            for m in re.finditer(pattern, stripped):
                mutated_line = stripped[:m.start()] + replacement + stripped[m.end():]
                if mutated_line != stripped:
                    candidates.append(Mutation(
                        id=f"M{mut_id:03d}",
                        file=fname,
                        line=line_idx + 1,
                        original=stripped,
                        mutated=mutated_line,
                        type="constant",
                        description=desc,
                    ))
                    mut_id += 1
                    break

        # Condition negation: negate if/else-if conditions
        cond_match = re.match(r"(.*\bif\s*\()(.+?)(\)\s*.*)$", stripped)
        if cond_match:
            prefix = cond_match.group(1)
            cond = cond_match.group(2)
            suffix = cond_match.group(3)
            mutated_line = f"{prefix}!({cond}){suffix}"
            candidates.append(Mutation(
                id=f"M{mut_id:03d}",
                file=fname,
                line=line_idx + 1,
                original=stripped,
                mutated=mutated_line,
                type="condition",
                description="negate_condition",
            ))
            mut_id += 1

    # Diversify: select mutations spread across types and lines
    if len(candidates) <= max_mutations:
        selected = candidates
    else:
        selected = _diversify(candidates, max_mutations)

    # Re-number selected mutations
    for i, m in enumerate(selected):
        m.id = f"M{i:03d}"

    return selected


def _diversify(candidates: list[Mutation], n: int) -> list[Mutation]:
    """Select n mutations from candidates, maximizing type and location diversity."""
    by_type: dict[str, list[Mutation]] = {}
    for m in candidates:
        by_type.setdefault(m.type, []).append(m)

    selected: list[Mutation] = []
    type_keys = list(by_type.keys())

    # Round-robin across types
    idx = 0
    while len(selected) < n:
        typ = type_keys[idx % len(type_keys)]
        pool = by_type[typ]
        if pool:
            # Pick from different lines (spread out)
            best = pool.pop(0)
            selected.append(best)
        idx += 1
        # If all pools empty, stop
        if all(len(v) == 0 for v in by_type.values()):
            break

    return selected


def _diversify_pairs(
    candidates: list[tuple[Path, Mutation]], n: int,
) -> list[tuple[Path, Mutation]]:
    """Select n (file, mutation) pairs, spreading across files and types."""
    by_file: dict[str, list[tuple[Path, Mutation]]] = {}
    for pair in candidates:
        key = pair[0].name
        by_file.setdefault(key, []).append(pair)

    selected: list[tuple[Path, Mutation]] = []
    file_keys = list(by_file.keys())
    idx = 0
    while len(selected) < n:
        key = file_keys[idx % len(file_keys)]
        pool = by_file[key]
        if pool:
            selected.append(pool.pop(0))
        idx += 1
        if all(len(v) == 0 for v in by_file.values()):
            break
    return selected


def write_mutated_file(
    original_path: Path,
    mutation: Mutation,
    output_dir: Path,
) -> Path:
    """Write a mutated copy of the RTL file."""
    try:
        code = original_path.read_text()
    except UnicodeDecodeError:
        code = original_path.read_text(encoding="latin-1")
    lines = code.splitlines()

    # Apply mutation at the specific line
    line_idx = mutation.line - 1
    original_line = lines[line_idx]
    # Replace the stripped content, preserving indentation
    indent = original_line[:len(original_line) - len(original_line.lstrip())]
    lines[line_idx] = indent + mutation.mutated

    output_path = output_dir / f"{mutation.id}_{original_path.name}"
    output_path.write_text("\n".join(lines) + "\n")
    return output_path


def process_design(design_dir: Path, max_mutations: int = 25) -> None:
    """Generate mutations for all RTL files in a design (capped at max_mutations total)."""
    rtl_dir = design_dir / "rtl"
    if not rtl_dir.exists():
        print(f"ERROR: No rtl/ directory in {design_dir}", file=sys.stderr)
        return

    mutations_dir = design_dir / "mutations"
    mutations_dir.mkdir(exist_ok=True)

    # Collect candidates from all files, then diversify across the design
    all_candidates: list[tuple[Path, Mutation]] = []

    rtl_files = sorted(rtl_dir.glob("*.v")) + sorted(rtl_dir.glob("*.sv"))
    per_file_limit = max(max_mutations, 50)  # generous per-file, trim at design level

    for vfile in rtl_files:
        mutations = generate_mutations(vfile, max_mutations=per_file_limit)
        for m in mutations:
            all_candidates.append((vfile, m))

    # Cap at design level
    if len(all_candidates) > max_mutations:
        all_candidates = _diversify_pairs(all_candidates, max_mutations)

    # Write mutated files
    all_mutations: list[Mutation] = []
    for i, (vfile, m) in enumerate(all_candidates):
        m.id = f"M{i:03d}"
        write_mutated_file(vfile, m, mutations_dir)
        all_mutations.append(m)

    # Write manifest
    manifest = {
        "design": design_dir.name,
        "total_mutations": len(all_mutations),
        "by_type": {},
        "mutations": [asdict(m) for m in all_mutations],
    }
    for m in all_mutations:
        manifest["by_type"][m.type] = manifest["by_type"].get(m.type, 0) + 1

    manifest_path = mutations_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2))

    print(f"{design_dir.name}: {len(all_mutations)} mutations generated -> {mutations_dir}")
    for typ, count in manifest["by_type"].items():
        print(f"  {typ}: {count}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate Verilog mutations for mutation testing",
    )
    parser.add_argument(
        "designs", nargs="*", type=Path,
        help="Design directories (e.g., hdl/alu hdl/aes)",
    )
    parser.add_argument(
        "--all", action="store_true",
        help="Process all designs in hdl/",
    )
    parser.add_argument(
        "--max", type=int, default=25,
        help="Max mutations per RTL file (default: 25)",
    )

    args = parser.parse_args()

    if args.all:
        hdl_dir = Path("hdl")
        designs = sorted(d for d in hdl_dir.iterdir() if d.is_dir() and (d / "rtl").exists())
    elif args.designs:
        designs = args.designs
    else:
        parser.print_help()
        sys.exit(1)

    for design in designs:
        if not design.exists():
            print(f"ERROR: Design directory not found: {design}", file=sys.stderr)
            continue
        process_design(design, max_mutations=args.max)


if __name__ == "__main__":
    main()
