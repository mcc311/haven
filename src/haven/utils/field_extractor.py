"""Seq-item field extraction — shared parser for sequence_generator and bo_optimizer."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class SeqItemFields:
    """Parsed field information from a UVM seq_item source file."""

    rand: dict[str, int] = field(default_factory=dict)
    """``{field_name: width_in_bits}`` for ``rand`` fields."""

    nonrand: set[str] = field(default_factory=set)
    """Names of non-rand fields."""

    @property
    def rand_names(self) -> set[str]:
        """Set of rand field names."""
        return set(self.rand)

    @property
    def all_names(self) -> set[str]:
        """Union of rand + nonrand names."""
        return self.rand_names | self.nonrand


def parse_seq_item_fields(seq_item_code: str) -> SeqItemFields:
    """Parse rand and non-rand fields from SystemVerilog seq_item source.

    Recognises declarations like::

        rand logic [7:0] data;
        logic [31:0] result;
        rand bit enable;

    Returns a ``SeqItemFields`` with ``rand`` (name→width) and ``nonrand`` (names).
    """
    result = SeqItemFields()

    # Match: optional "rand" + type + optional [N:0] + name + optional [M:0] + ;
    for m in re.finditer(
        r"^\s*(rand\s+)?(?:logic|bit|int|integer|reg|byte|shortint|longint|"
        r"\w+_t)\s*(?:\[(\d+):0\])?\s*(\w+)\s*(?:\[.*?\])?\s*;",
        seq_item_code,
        re.MULTILINE,
    ):
        is_rand = bool(m.group(1))
        width_hi = m.group(2)
        name = m.group(3)
        width = (int(width_hi) + 1) if width_hi else 1

        if is_rand:
            result.rand[name] = width
        else:
            result.nonrand.add(name)

    return result
