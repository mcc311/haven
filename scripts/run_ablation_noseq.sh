#!/usr/bin/env tcsh
# Run VCS directly on ablation_noseq dirs (bypass HAVEN Phase 6 regen)
# Usage: tcsh scripts/run_ablation_noseq.sh <design_dir>
# Example: tcsh scripts/run_ablation_noseq.sh output/ablation_noseq_alu_top

source /usr/cad/synopsys/CIC/vcs.cshrc

set DESIGN_DIR = "$1"
if ( "$DESIGN_DIR" == "" ) then
    echo "Usage: $0 <ablation_dir>"
    exit 1
endif

set FINAL = "${DESIGN_DIR}/final"
if ( ! -d "$FINAL" ) then
    echo "ERROR: $FINAL not found"
    exit 1
endif

cd "$FINAL"

# Extract module name from filelist
set MODULE = `basename "$DESIGN_DIR" | sed 's/ablation_noseq_//'`
echo "=== Ablation w/o Sequences: $MODULE ==="
echo "Dir: $FINAL"
date

# Clean old artifacts (but preserve SV source files)
echo "--- Cleaning old artifacts ---"
rm -rf csrc simv simv.daidir simv.vdb simv_*.vdb cm.log *.log
rm -rf ${MODULE}_urgReport

# Compile
echo "--- Compiling ---"
vcs -sverilog -ntb_opts uvm \
    -cm line+cond+tgl+fsm+branch \
    -timescale=1ns/1ps \
    +incdir+. \
    +verilog2001ext+.v \
    +error+100 \
    -f ${MODULE}_filelist.f \
    -o simv \
    -l compile.log

if ( $status != 0 ) then
    echo "ERROR: Compile failed for $MODULE"
    tail -30 compile.log
    exit 1
endif
echo "Compile OK"

# Simulate
echo "--- Simulating ---"
./simv +UVM_TESTNAME=${MODULE}_test \
    +UVM_TIMEOUT=2000000 \
    +UVM_VERBOSITY=UVM_MEDIUM \
    -cm line+cond+tgl+fsm+branch \
    -l simv.log

set SIM_STATUS = $status
echo "Simulation exit code: $SIM_STATUS"

# Check for basic sim output
grep -c "SCOREBOARD" simv.log
grep "UVM_FATAL" simv.log | head -5

# Collect coverage with URG
echo "--- Running URG ---"
urg -dir simv.vdb \
    -metric line+branch+tgl+fsm+cond \
    -format text \
    -report ${MODULE}_urgReport

if ( $status != 0 ) then
    echo "WARNING: URG failed, trying with all .vdb files"
    set VDB_FILES = `ls -d *.vdb`
    if ( "$VDB_FILES" != "" ) then
        urg -dir $VDB_FILES[1] \
            -metric line+branch+tgl+fsm+cond \
            -format text \
            -report ${MODULE}_urgReport
    endif
endif

# Display coverage summary
echo ""
echo "=== Coverage Results: $MODULE ==="
if ( -f ${MODULE}_urgReport/dashboard.txt ) then
    cat ${MODULE}_urgReport/dashboard.txt
else
    echo "No coverage report generated"
endif

echo ""
echo "=== Scoreboard Summary ==="
grep "SCOREBOARD" simv.log | tail -5

echo ""
date
echo "=== Done: $MODULE ==="
