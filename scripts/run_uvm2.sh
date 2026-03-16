#!/usr/bin/env bash
# Run UVM² pipeline on all 9 HAVEN benchmark designs.
#
# Prerequisites:
#   1. python3 scripts/setup_uvm2.py   (set up UVM² baseline)
#   2. source /usr/cad/synopsys/CIC/vcs.cshrc  (VCS environment)
#   3. OPENAI_API_KEY set in environment
#
# Usage:
#   bash scripts/run_uvm2.sh              # all 9 designs
#   bash scripts/run_uvm2.sh aes_core     # single design
#   bash scripts/run_uvm2.sh --stage1     # Stage 1 only (no coverage improvement)

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
UVM2_DIR="$PROJECT_ROOT/results/uvm2_baseline"

if [ ! -d "$UVM2_DIR" ]; then
    echo "ERROR: UVM² baseline not found at $UVM2_DIR"
    echo "Run: python3 scripts/setup_uvm2.py"
    exit 1
fi

if [ -z "${OPENAI_API_KEY:-}" ]; then
    # Try loading from .env
    if [ -f "$PROJECT_ROOT/.env" ]; then
        export OPENAI_API_KEY=$(grep OPENAI_API_KEY "$PROJECT_ROOT/.env" | cut -d= -f2- | tr -d '"' | tr -d "'")
    fi
    if [ -z "${OPENAI_API_KEY:-}" ]; then
        echo "ERROR: OPENAI_API_KEY not set"
        exit 1
    fi
fi

# ── EDA Tool Environment (bash equivalent of vcs.cshrc) ─────────────
export VCS_HOME=/usr/cad/synopsys/vcs/2024.09-sp2
export PATH=$VCS_HOME/bin:$VCS_HOME/amd64/bin:$PATH
export UVM_HOME=$VCS_HOME/etc/uvm-1.2
export SNPSLMD_LICENSE_FILE=26585@lshc
export LM_LICENSE_FILE=26585@lshc
export VCS_CC=gcc

# ── Parse arguments ──────────────────────────────────────────────────

ALL_DESIGNS=(aes_core alu_top keccak spi_top uart_top i2c_master_top
             can_top ethmac sdrc_top)
DESIGN_KEYS=(aes alu sha3 spi uart i2c can ethmac sdram)

STAGE1_ONLY=false
SELECTED_DESIGNS=()

for arg in "$@"; do
    if [ "$arg" = "--stage1" ]; then
        STAGE1_ONLY=true
    else
        SELECTED_DESIGNS+=("$arg")
    fi
done

if [ ${#SELECTED_DESIGNS[@]} -eq 0 ]; then
    SELECTED_DESIGNS=("${ALL_DESIGNS[@]}")
fi

# ── Logging ──────────────────────────────────────────────────────────

TIMESTAMP=$(date +%Y%m%d_%H%M%S)
LOG_DIR="$UVM2_DIR/logs"
mkdir -p "$LOG_DIR"
SUMMARY_LOG="$LOG_DIR/summary_${TIMESTAMP}.log"

log() {
    echo "[$(date +%H:%M:%S)] $*" | tee -a "$SUMMARY_LOG"
}

# ── Get design key from module name ─────────────────────────────────

get_design_key() {
    local module_name="$1"
    case "$module_name" in
        aes_core)         echo "aes" ;;
        alu_top)          echo "alu" ;;
        keccak)           echo "keccak" ;;  # NOTE: config file is sha3
        spi_top)          echo "spi" ;;
        uart_top)         echo "uart" ;;
        i2c_master_top)   echo "i2c" ;;
        can_top)          echo "can" ;;
        ethmac)           echo "ethmac" ;;
        sdrc_top)         echo "sdram" ;;
        *) echo "$module_name" ;;
    esac
}

# ── Results collection ───────────────────────────────────────────────

RESULTS_JSON="$UVM2_DIR/coverage_results.json"

collect_coverage() {
    local design="$1"
    local sim_dir="$UVM2_DIR/module/$design/sim"

    if [ -d "$sim_dir/coverage/cov.vdb" ]; then
        log "  Collecting coverage for $design..."
        local report_dir="$UVM2_DIR/module/$design/coverage_report"
        mkdir -p "$report_dir"

        # Run URG from UVM2 dir
        (cd "$UVM2_DIR" && urg -dir "$sim_dir/coverage/cov.vdb" \
            -report "$report_dir" 2>&1) | tee -a "$LOG_DIR/${design}_urg.log"

        # Extract coverage using our script
        python3 "$SCRIPT_DIR/extract_uvm2_coverage.py" "$design" \
            --report-dir "$report_dir" \
            --output "$RESULTS_JSON"
    else
        log "  WARNING: No coverage VDB found for $design"
        # Record as failed
        python3 "$SCRIPT_DIR/extract_uvm2_coverage.py" "$design" \
            --failed --output "$RESULTS_JSON"
    fi
}

# ── Run UVM² on a single design ─────────────────────────────────────

run_design() {
    local design="$1"
    local design_key
    design_key=$(get_design_key "$design")
    local config_file="$UVM2_DIR/configs/module_info_${design_key}.json"

    # sha3 config key is "sha3" but design name is "keccak"
    if [ "$design" = "keccak" ]; then
        config_file="$UVM2_DIR/configs/module_info_sha3.json"
    fi

    if [ ! -f "$config_file" ]; then
        log "  ERROR: Config not found: $config_file"
        return 1
    fi

    log "=== Running UVM² on $design ==="
    local start_time=$SECONDS

    # Set module_info.json for this design
    cp "$config_file" "$UVM2_DIR/module_info.json"
    log "  Config: $config_file"

    # Clean previous run artifacts
    cd "$UVM2_DIR" || return 1
    rm -rf urgReport simulation_success.txt
    rm -f ./auto_coverage/uncovered_code ./auto_coverage/uncovered_bins.txt \
          ./auto_coverage/extracted_coverage_data.txt
    rm -f ./auto_seq/seq_class_name.txt
    rm -f ./auto_add_seq/new_seq_name.txt ./auto_add_seq/input_signal.txt
    rm -f ./fix_component_code/check_errors.txt

    # Clean sim directory
    local sim_dir="$UVM2_DIR/module/$design/sim"
    if [ -d "$sim_dir" ]; then
        (cd "$sim_dir" && make clean 2>/dev/null)
    fi

    # Stage 1: Generate + compile + simulate
    log "  Stage 1: initial_tb.sh"
    bash ./initial_tb.sh 2>&1 | tee "$LOG_DIR/${design}_initial.log"
    local stage1_exit=${PIPESTATUS[0]}

    if [ $stage1_exit -ne 0 ]; then
        log "  Stage 1 FAILED (exit code $stage1_exit)"
        collect_coverage "$design"
        local elapsed=$(( SECONDS - start_time ))
        log "=== Done: $design (FAILED, ${elapsed}s) ==="
        return 1
    fi

    # Stage 2: Coverage improvement (if requested and Stage 1 passed)
    if [ -f "$UVM2_DIR/simulation_success.txt" ] && [ "$STAGE1_ONLY" = false ]; then
        log "  Stage 2: increase_seq.sh"
        bash ./increase_seq.sh 2>&1 | tee "$LOG_DIR/${design}_increase.log"
        local stage2_exit=${PIPESTATUS[0]}
        if [ $stage2_exit -ne 0 ]; then
            log "  Stage 2 FAILED (exit code $stage2_exit) — using Stage 1 results"
        fi
    elif [ ! -f "$UVM2_DIR/simulation_success.txt" ]; then
        log "  Skipping Stage 2: simulation_success.txt not found"
    else
        log "  Skipping Stage 2: --stage1 flag"
    fi

    # Collect coverage
    collect_coverage "$design"

    local elapsed=$(( SECONDS - start_time ))
    log "=== Done: $design (${elapsed}s) ==="
}

# ── Main loop ────────────────────────────────────────────────────────

log "UVM² Baseline Run — $TIMESTAMP"
log "Designs: ${SELECTED_DESIGNS[*]}"
log "Stage 1 only: $STAGE1_ONLY"
log ""

# Initialize results JSON
if [ ! -f "$RESULTS_JSON" ]; then
    echo "{}" > "$RESULTS_JSON"
fi

PASS=0
FAIL=0
TOTAL_START=$SECONDS

for design in "${SELECTED_DESIGNS[@]}"; do
    if run_design "$design"; then
        PASS=$((PASS + 1))
    else
        FAIL=$((FAIL + 1))
    fi
    log ""
done

TOTAL_ELAPSED=$(( SECONDS - TOTAL_START ))

log "============================================"
log "SUMMARY"
log "============================================"
log "Total designs: ${#SELECTED_DESIGNS[@]}"
log "Passed:        $PASS"
log "Failed:        $FAIL"
log "Total time:    ${TOTAL_ELAPSED}s"
log "Results:       $RESULTS_JSON"
log "Logs:          $LOG_DIR/"
log "============================================"
