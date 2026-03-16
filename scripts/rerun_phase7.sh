#!/usr/bin/env bash
# Re-run Phase 7 only for all 9 paper designs.
# Uses Phase 7-only mode: skips Phase 6, pre-loads coverage from IR.
set -euo pipefail
cd "$(dirname "$0")/.."  # ensure we run from repo root

DESIGNS=(
  "aes:output/20260302_171617_aes_core"
  "alu:output/20260301_155343_alu_top"
  "sha3:output/20260301_164649_keccak"
  "spi:output/20260301_171317_spi_top"
  "uart:output/20260302_103812_uart_top"
  "i2c:output/20260302_171615_i2c_master_top"
  "can:output/20260302_015117_can_top"
  "ethmac:output/20260302_171614_ethmac"
  "sdram:output/20260302_015117_sdrc_top"
)

for entry in "${DESIGNS[@]}"; do
  name="${entry%%:*}"
  dir="${entry##*:}"
  echo "=== $name: $dir ==="

  # 1. Count Phase 4 sequences and remove Phase 7 extras
  p4_count=$(ls "$dir/ir/phase4_sequences/" 2>/dev/null | wc -l)
  final_count=$(ls "$dir/final/"/sequence_*.sv 2>/dev/null | wc -l)
  p7_extra=$((final_count - p4_count))
  echo "  Phase 4: $p4_count seqs, Final: $final_count seqs, Removing: $p7_extra"

  for i in $(seq $((p4_count + 1)) $final_count); do
    rm -f "$dir/final/sequence_${i}.sv"
  done

  # 2. Restore components from Phase 5 IR (remove any Phase 7 BO modifications)
  module=$(python3 -c "import json; print(json.load(open('$dir/ir/phase0_config.json'))['module_name'])")
  if [ -d "$dir/ir/phase5_components" ]; then
    for comp in "$dir/ir/phase5_components/"*.sv; do
      base=$(basename "$comp")
      cp "$comp" "$dir/final/${module}_${base}"
    done
    echo "  Restored Phase 5 components"
  fi

  # 3. Re-render pkg.sv and test.sv to match remaining sequences
  python3 << PYEOF
import re
from pathlib import Path

final = Path('$dir/final')
module = '$module'
p4_count = $p4_count

seq_files = sorted(final.glob('sequence_*.sv'),
                   key=lambda p: int(re.search(r'sequence_(\d+)', p.name).group(1)))

# --- Fix pkg.sv: strip ALL sequence includes, re-add after "// Sequences" ---
pkg_path = final / f'{module}_pkg.sv'
if pkg_path.exists():
    lines = pkg_path.read_text().splitlines()
    cleaned = [l for l in lines if not re.match(r'\s*\x60include\s+"sequence_\d+\.sv"', l)]
    out = []
    for line in cleaned:
        out.append(line)
        if '// Sequences' in line:
            for i in range(len(seq_files)):
                out.append(f'  \x60include "sequence_{i+1}.sv"')
    pkg_path.write_text('\n'.join(out) + '\n')
    print(f'  Re-rendered pkg.sv: {len(seq_files)} sequence includes')

# --- Fix test.sv: remove seq_N blocks for N > p4_count ---
test_path = final / f'{module}_test.sv'
if test_path.exists():
    test = test_path.read_text()
    for i in range(p4_count + 1, 200):
        test = re.sub(
            rf'\n\s+\w+\s+seq_{i};\n\s+seq_{i}\s*=.*?create\(.*?\);\n\s+seq_{i}\.start\(.*?\);\n',
            '\n', test)
    test_path.write_text(test)
    print(f'  Re-rendered test.sv: removed refs to sequences > {p4_count}')
PYEOF

  # 4. Reset ONLY Phase 7 status (keep Phase 6 completed)
  python3 -c "
import json
p = '$dir/status.json'
d = json.load(open(p))
if '7' in d['phases']:
    d['phases']['7']['status'] = 'pending'
    d['phases']['7'].pop('started_at', None)
    d['phases']['7'].pop('completed_at', None)
    d['phases']['7'].pop('duration_seconds', None)
json.dump(d, open(p, 'w'), indent=2)
print(f'  Reset Phase 7 status (Phase 6 kept completed)')
"

  # 5. Run Phase 7 only
  echo "  Running haven --from $dir --until 7 ..."
  uv run haven --from "$dir" --until 7
  echo "  Done: $name"
  echo ""
done
