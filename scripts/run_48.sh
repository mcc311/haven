#!/bin/bash
# Run 3x16 = 48 full pipeline experiments (Phase 0-7)
# 4 parallel groups, balanced by expected runtime
#
# Usage: bash scripts/run_48.sh
# Logs: logs/run48_group{1-4}.log

set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p logs

# Group designs by estimated runtime (balance heavy/light)
GROUP1="hdl/ethmac hdl/axil_ram hdl/ue_timer hdl/alu"
GROUP2="hdl/sdram hdl/ue_gpio hdl/sha3 hdl/simple_spi"
GROUP3="hdl/can hdl/ue_spi hdl/aes hdl/gpio"
GROUP4="hdl/i2c hdl/ue_uart hdl/spi hdl/uart"

run_group() {
    local group_id=$1
    shift
    local designs=("$@")

    echo "[Group $group_id] Starting: ${designs[*]}"

    for run in 1 2 3; do
        echo "[Group $group_id] === Run $run/3 ==="
        for design in "${designs[@]}"; do
            name=$(basename "$design")
            echo "[Group $group_id] Run $run: $name ($(date '+%H:%M:%S'))"
            uv run haven "$design" --until 7 2>&1 | tail -5
            echo "[Group $group_id] Run $run: $name done ($(date '+%H:%M:%S'))"
        done
    done

    echo "[Group $group_id] All 3 runs complete."
}

echo "=== Starting 48-run experiment (4 parallel groups) ==="
echo "=== Threshold: 100%, $(date) ==="

run_group 1 $GROUP1 > logs/run48_group1.log 2>&1 &
PID1=$!

run_group 2 $GROUP2 > logs/run48_group2.log 2>&1 &
PID2=$!

run_group 3 $GROUP3 > logs/run48_group3.log 2>&1 &
PID3=$!

run_group 4 $GROUP4 > logs/run48_group4.log 2>&1 &
PID4=$!

echo "Launched 4 groups: PIDs $PID1 $PID2 $PID3 $PID4"
echo "Monitor: tail -f logs/run48_group{1,2,3,4}.log"
echo "Wait:    wait $PID1 $PID2 $PID3 $PID4"

wait $PID1 $PID2 $PID3 $PID4
echo "=== All 48 runs complete. $(date) ==="
