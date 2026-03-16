"""DSL schema for protocol-aware UVM sequences.

Defines a structured JSON representation of sequences that separates
structure (LLM) from parameters (BO) from code (codegen).

Uses Pydantic discriminated unions so each step type has only its
relevant fields — gives precise JSON schema for with_structured_output()
and free validation.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator


# ── BO-tunable parameters ──────────────────────────────────────


class DSLParamRange(BaseModel):
    """Numeric range for BO-tunable int parameters."""

    low: int
    high: int


class DSLParam(BaseModel):
    """BO-tunable parameter. Codegen emits as static class member + $value$plusargs."""

    name: str
    type: Literal["int", "enum", "bool"]
    range: DSLParamRange | None = None
    choices: list[str] | None = None
    default: int | str | None = None


# ── Local variable declarations ────────────────────────────────


class DSLLocal(BaseModel):
    """Local variable declaration in sequence body()."""

    name: str
    type: str = "logic"
    width: int = 32


# ── Step types (discriminated union) ───────────────────────────


class RegisterWriteStep(BaseModel):
    """Write a value to a register address via bus transaction."""

    type: Literal["register_write"] = "register_write"
    name: str
    addr: str
    value: str


class RegisterReadStep(BaseModel):
    """Read a register and store the result in a local variable."""

    type: Literal["register_read"] = "register_read"
    name: str
    addr: str
    store: str


class PollStep(BaseModel):
    """Poll a register until a condition is met or timeout.

    ``addr`` is the register to read each iteration.
    ``store`` holds the read value each iteration (referenced in ``condition``).
    ``condition`` is a SV expression checked each iteration.
    """

    type: Literal["poll"] = "poll"
    name: str
    addr: str
    store: str
    condition: str
    timeout: int = 1000
    on_timeout: Literal["abort"] = "abort"

    @field_validator("timeout", mode="before")
    @classmethod
    def _coerce_timeout(cls, v: object) -> int:
        if isinstance(v, str):
            try:
                return int(v)
            except ValueError:
                return 1000
        return v  # type: ignore[return-value]


class RandomizeSendStep(BaseModel):
    """Send randomized transactions with optional inline constraints."""

    type: Literal["randomize_send"] = "randomize_send"
    name: str
    repeat: int
    constraints: list[str] = []

    @field_validator("repeat", mode="before")
    @classmethod
    def _coerce_repeat(cls, v: object) -> int:
        """LLM sometimes emits variable names like 'crv_count' — use default."""
        if isinstance(v, str):
            try:
                return int(v)
            except ValueError:
                return 10
        return v  # type: ignore[return-value]


class DelayStep(BaseModel):
    """Wait N clock cycles (emitted as NOP reads to a safe address)."""

    type: Literal["delay"] = "delay"
    name: str
    cycles: int

    @field_validator("cycles", mode="before")
    @classmethod
    def _coerce_cycles(cls, v: object) -> int:
        """LLM sometimes emits variable names — use default."""
        if isinstance(v, str):
            try:
                return int(v)
            except ValueError:
                return 100
        return v  # type: ignore[return-value]


class MemoryWriteStep(BaseModel):
    """Write data to external memory via BFM backdoor.

    Used to prepare TX buffers, buffer descriptors in DMA address space.
    """

    type: Literal["memory_write"] = "memory_write"
    name: str
    addr: str   # Memory address (SV expression)
    value: str  # Data value (SV expression)


class BFMActionStep(BaseModel):
    """Trigger a predefined action on a BFM."""

    type: Literal["bfm_action"] = "bfm_action"
    name: str
    bfm: str              # BFM protocol identifier (e.g., "mii_phy")
    action: str           # Task name (e.g., "send_frame")
    params: dict[str, str] = {}


DSLStep = Annotated[
    RegisterWriteStep | RegisterReadStep | PollStep | RandomizeSendStep
    | DelayStep | MemoryWriteStep | BFMActionStep,
    Field(discriminator="type"),
]


# ── Bus field mapping ──────────────────────────────────────────


class BusFieldMapping(BaseModel):
    """Maps seq_item field names to bus roles for codegen.

    When None (simple designs like ALU), codegen can only emit
    randomize_send steps — register_write/read/poll are skipped.
    """

    addr: str
    data: str
    we: str
    read_data: str
    sel: str | None = None
    nop_addr: str = "0"
    # Wishbone handshake signals (for protocol driver/monitor templates)
    cyc: str | None = None   # e.g. "wb_cyc_i"
    stb: str | None = None   # e.g. "wb_stb_i"
    ack: str | None = None   # e.g. "wb_ack_o"
    # AXI4-Lite channel signals (for AXI4-Lite driver/monitor templates)
    awaddr: str | None = None
    awvalid: str | None = None
    awready: str | None = None
    awprot: str | None = None
    wdata: str | None = None
    wvalid: str | None = None
    wready: str | None = None
    wstrb: str | None = None
    bresp: str | None = None
    bvalid: str | None = None
    bready: str | None = None
    araddr: str | None = None
    arvalid: str | None = None
    arready: str | None = None
    arprot: str | None = None
    rdata: str | None = None
    rvalid: str | None = None
    rready: str | None = None
    rresp: str | None = None


# ── Sequence and set ───────────────────────────────────────────


class DSLSequence(BaseModel):
    """A single protocol-aware sequence definition."""

    name: str
    description: str
    function_point: str | None = None
    params: list[DSLParam] = []
    locals: list[DSLLocal] = []
    init_steps: list[DSLStep] = []
    steps: list[DSLStep]


class DSLSequenceSet(BaseModel):
    """Complete set of DSL sequences for a design."""

    module_name: str
    sequences: list[DSLSequence]


# ── BFM configuration ────────────────────────────────────────


class BFMConfig(BaseModel):
    """Configuration for a deterministic protocol BFM template.

    Produced by Phase 2B (LLM protocol detection), consumed by
    template engine to instantiate BFM modules in top.sv.
    """

    protocol: Literal[
        "wishbone_slave", "mii_phy", "spi_slave", "i2c_slave", "sdram_model",
        "uart_serial", "gpio",
    ]
    signals: dict[str, str] = {}  # logical_name → actual_port_name
    params: dict[str, Any] = {}  # protocol-specific parameters (may contain nested dicts)
