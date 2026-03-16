"""Phase 3 validation: rule-based component validator (no LLM needed)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class ValidationResult:
    """Result of validating a generated UVM component against the blueprint."""

    ok: bool
    errors: list[str] = field(default_factory=list)


class ArchAssist:
    """Rule-based validator for LLM-generated UVM components.

    Checks naming conventions, signal presence, TLM port declarations,
    and other structural requirements defined by the UVM Blueprint.
    """

    def validate(
        self,
        code: str,
        comp_name: str,
        blueprint: dict,
        existing: dict[str, str],
    ) -> ValidationResult:
        """Validate a generated component against the blueprint.

        Parameters
        ----------
        code:
            Generated SystemVerilog source code.
        comp_name:
            Component type name (e.g. ``"driver"``, ``"monitor"``).
        blueprint:
            UVM Blueprint JSON.
        existing:
            Previously generated components (name -> code).

        Returns
        -------
        ValidationResult
            ``ok=True`` if all checks pass, otherwise ``ok=False`` with error list.
        """
        errors: list[str] = []
        module_name = blueprint.get("module_name", "DUT")

        # Check class name
        expected_class = f"{module_name}_{comp_name}"
        if expected_class not in code:
            errors.append(f"Class name mismatch: expected '{expected_class}'")

        # Check signal names exist in relevant components
        data_contracts = blueprint.get("data_contracts", {})
        seq_item_fields = data_contracts.get("seq_item_fields", [])

        if comp_name == "seq_item":
            # seq_item must declare ALL fields (input + output)
            for fld in seq_item_fields:
                if fld["name"] not in code:
                    errors.append(f"Missing signal: {fld['name']}")
        elif comp_name == "driver":
            # Driver only drives INPUT signals — don't require outputs
            for fld in seq_item_fields:
                if fld.get("direction") == "input" and fld["name"] not in code:
                    errors.append(f"Missing input signal: {fld['name']}")
        elif comp_name == "monitor":
            # Monitor samples ALL signals (input + output) for transaction recording
            for fld in seq_item_fields:
                if fld["name"] not in code:
                    errors.append(f"Missing signal: {fld['name']}")

        # Check UVM macro
        expected_macro = self._expected_macro(comp_name, module_name)
        if expected_macro and expected_macro not in code:
            errors.append(f"Missing UVM macro: {expected_macro}")

        # Component-specific checks
        if comp_name == "monitor":
            if "uvm_analysis_port" not in code:
                errors.append("Monitor missing uvm_analysis_port declaration")

        if comp_name == "driver":
            if "seq_item_port" not in code:
                errors.append("Driver missing seq_item_port usage")

        if comp_name == "seq_item":
            if "uvm_object_utils" not in code and "uvm_sequence_item" not in code:
                errors.append("seq_item missing UVM registration macro")
            # Check rand fields — but skip bus handshake signals (driver controls those)
            input_fields = [f for f in seq_item_fields if f.get("is_rand")]
            for fld in input_fields:
                if self._is_bus_handshake(fld["name"]):
                    continue
                pattern = rf"\brand\b.*\b{re.escape(fld['name'])}\b"
                if not re.search(pattern, code):
                    errors.append(f"seq_item field '{fld['name']}' should be rand")

        if comp_name == "subscriber":
            if "covergroup" not in code.lower() and "coverpoint" not in code.lower():
                errors.append("Subscriber missing coverage constructs")

        return ValidationResult(ok=len(errors) == 0, errors=errors)

    _BUS_HANDSHAKE_PATTERNS = re.compile(
        r"(?:^|_)(?:cyc|stb|ack|sel|enable|ready|valid|"
        r"htrans|hsel|penable|psel)(?:_[io])?$",
        re.IGNORECASE,
    )

    @classmethod
    def _is_bus_handshake(cls, name: str) -> bool:
        """Return True if *name* is a bus protocol handshake signal."""
        return cls._BUS_HANDSHAKE_PATTERNS.search(name) is not None

    @staticmethod
    def _expected_macro(comp_name: str, module_name: str) -> str | None:
        """Return the expected UVM registration macro for a component type."""
        class_name = f"{module_name}_{comp_name}"
        object_types = {"seq_item", "sequence"}
        if comp_name in object_types:
            return f"`uvm_object_utils({class_name})"
        component_types = {"driver", "monitor", "subscriber"}
        if comp_name in component_types:
            return f"`uvm_component_utils({class_name})"
        return None
