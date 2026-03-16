#!/bin/bash
# Run 1x16 full pipeline experiments (Phase 0-7)
# 4 parallel groups with +vcs+lic+wait (no license contention)
#
# Usage: bash scripts/run_16.sh [run_id]
# Logs: logs/run16_group{1-4}.log

set -uo pipefail
cd "$(dirname "$0")/.."

RUN_ID=${1:-1}
mkdir -p logs

GROUP1="hdl/ethmac hdl/axil_ram hdl/ue_timer hdl/alu"
GROUP2="hdl/sdram hdl/ue_gpio hdl/simple_spi"
GROUP3="hdl/can hdl/ue_spi hdl/aes hdl/gpio"
GROUP4="hdl/i2c hdl/ue_uart hdl/spi hdl/uart"

run_group() {
    local group_id=$1
    shift
    local designs=("$@")

    echo "[Group $group_id] Starting: ${designs[*]}"

    for design in "${designs[@]}"; do
        name=$(basename "$design")
        echo "[Group $group_id] $name ($(date '+%H:%M:%S'))"
        uv run haven "$design" --until 7 2>&1 | tail -5 || echo "[Group $group_id] $name FAILED (exit $?)"
        echo "[Group $group_id] $name done ($(date '+%H:%M:%S'))"
    done

    echo "[Group $group_id] All designs complete."
}

echo "=== Run $RUN_ID: 16 designs, 4 parallel groups ($(date)) ==="

run_group 1 $GROUP1 > logs/run16_r${RUN_ID}_g1.log 2>&1 &
PID1=$!

run_group 2 $GROUP2 > logs/run16_r${RUN_ID}_g2.log 2>&1 &
PID2=$!

run_group 3 $GROUP3 > logs/run16_r${RUN_ID}_g3.log 2>&1 &
PID3=$!

run_group 4 $GROUP4 > logs/run16_r${RUN_ID}_g4.log 2>&1 &
PID4=$!

echo "Launched 4 groups: PIDs $PID1 $PID2 $PID3 $PID4"
echo "Monitor: tail -f logs/run16_r${RUN_ID}_g{1,2,3,4}.log"

wait $PID1 $PID2 $PID3 $PID4
echo "=== Run $RUN_ID complete. $(date) ==="
