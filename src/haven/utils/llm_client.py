"""LLM client — unified interface via langchain_openai with prompt loading and token tracking."""

from __future__ import annotations

import json
import logging
import re
import warnings
from pathlib import Path

from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage
from pydantic import BaseModel

log = logging.getLogger(__name__)

# Directory containing LLM prompt templates
_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

# Default models — can be overridden via config
DEFAULT_PLANNING_MODEL = "gpt-5.2-codex"
DEFAULT_CODING_MODEL = "gpt-5.2-codex"
DEFAULT_TEMPERATURE = 0.3


class TokenTracker:
    """Global token usage tracker, aggregated per phase.

    Usage::

        tracker = TokenTracker()
        tracker.set_phase(1)
        # ... LLM calls happen, tracked via LLMClient ...
        tracker.add(prompt_tokens=100, completion_tokens=50)
        print(tracker.summary())  # per-phase + total
    """

    def __init__(self) -> None:
        self._current_phase: int | str = "unknown"
        self._per_phase: dict[str, dict[str, int]] = {}
        self._total_prompt = 0
        self._total_completion = 0
        self._call_count = 0

    def set_phase(self, phase: int | str) -> None:
        """Set the current phase for subsequent token tracking."""
        self._current_phase = str(phase)

    def add(self, prompt_tokens: int, completion_tokens: int) -> None:
        """Record token usage for the current phase."""
        key = str(self._current_phase)
        if key not in self._per_phase:
            self._per_phase[key] = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}
        self._per_phase[key]["prompt_tokens"] += prompt_tokens
        self._per_phase[key]["completion_tokens"] += completion_tokens
        self._per_phase[key]["calls"] += 1
        self._total_prompt += prompt_tokens
        self._total_completion += completion_tokens
        self._call_count += 1

    def summary(self) -> dict:
        """Return complete token usage summary."""
        return {
            "per_phase": dict(self._per_phase),
            "total": {
                "prompt_tokens": self._total_prompt,
                "completion_tokens": self._total_completion,
                "total_tokens": self._total_prompt + self._total_completion,
                "calls": self._call_count,
            },
        }


# Global singleton — shared across all LLMClient instances in a pipeline run
_global_tracker: TokenTracker | None = None


def get_token_tracker() -> TokenTracker:
    """Get or create the global token tracker."""
    global _global_tracker
    if _global_tracker is None:
        _global_tracker = TokenTracker()
    return _global_tracker


def reset_token_tracker() -> TokenTracker:
    """Reset and return a fresh global token tracker (call at pipeline start)."""
    global _global_tracker
    _global_tracker = TokenTracker()
    return _global_tracker


class LLMClient:
    """Thin wrapper around langchain_openai.ChatOpenAI for HAVEN's LLM needs.

    Features:
    - Loads prompt templates from ``src/haven/prompts/``
    - Supports JSON response mode
    - Tracks cumulative token usage
    - Two roles: ``planning`` (gpt-5.2) and ``coding`` (gpt-5.2-codex)
    """

    def __init__(self, model: str | None = None, temperature: float | None = None) -> None:
        self.model_name = model or DEFAULT_CODING_MODEL
        self.temperature = temperature if temperature is not None else DEFAULT_TEMPERATURE

        # Build ChatOpenAI kwargs
        kwargs: dict = {"model": self.model_name}
        # Codex models don't support temperature
        if "codex" not in self.model_name.lower():
            kwargs["temperature"] = self.temperature

        self.llm = ChatOpenAI(**kwargs)

    @classmethod
    def for_planning(cls, config: dict | None = None) -> LLMClient:
        """Create a client for planning/reasoning tasks (Phase 1, 2, 6 analysis)."""
        llm_cfg = (config or {}).get("llm", {})
        return cls(
            model=llm_cfg.get("planning_model", DEFAULT_PLANNING_MODEL),
            temperature=llm_cfg.get("temperature", DEFAULT_TEMPERATURE),
        )

    @classmethod
    def for_coding(cls, config: dict | None = None) -> LLMClient:
        """Create a client for code generation tasks (Phase 3, 4, 5 fix, 6 directed test)."""
        llm_cfg = (config or {}).get("llm", {})
        return cls(
            model=llm_cfg.get("coding_model", DEFAULT_CODING_MODEL),
            temperature=llm_cfg.get("temperature", DEFAULT_TEMPERATURE),
        )

    def call(self, prompt: str, *, response_format: str | None = None) -> dict | str:
        """Send a prompt to the LLM and return the response.

        Parameters
        ----------
        prompt:
            The full prompt string.
        response_format:
            If ``"json"``, request structured JSON output and parse it.

        Returns
        -------
        dict | str
            Parsed JSON dict if ``response_format="json"``, else raw text.
        """
        log.debug("LLM call: model=%s, prompt_len=%d", self.model_name, len(prompt))

        llm = self.llm
        if response_format == "json":
            llm = llm.bind(response_format={"type": "json_object"})

        message = HumanMessage(content=prompt)
        response = llm.invoke([message])

        # Track tokens (global tracker)
        usage = response.usage_metadata
        if usage:
            in_tok = usage.get("input_tokens", 0)
            out_tok = usage.get("output_tokens", 0)
            get_token_tracker().add(in_tok, out_tok)
            log.debug("Tokens: input=%d, output=%d", in_tok, out_tok)

        content = response.content

        # Responses API (codex) may return content as a list of blocks
        if isinstance(content, list):
            content = "".join(
                block.get("text", "") if isinstance(block, dict) else str(block)
                for block in content
            )

        if response_format == "json":
            return json.loads(content)
        return self._strip_markdown_fences(content)

    def call_structured(self, prompt: str, schema: type[BaseModel]) -> BaseModel:
        """Call LLM with structured output, returning a Pydantic model instance.

        Uses ``with_structured_output()`` to guarantee the response conforms
        to *schema*.  No post-hoc stripping or parsing required.

        Parameters
        ----------
        prompt:
            The full prompt string.
        schema:
            A Pydantic ``BaseModel`` subclass describing the expected output.

        Returns
        -------
        BaseModel
            An instance of *schema* populated by the LLM.
        """
        log.debug(
            "LLM structured call: model=%s, schema=%s, prompt_len=%d",
            self.model_name, schema.__name__, len(prompt),
        )

        llm_structured = self.llm.with_structured_output(
            schema, include_raw=True, method="function_calling",
        )
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Pydantic serializer warnings")
            result = llm_structured.invoke([HumanMessage(content=prompt)])

        # include_raw=True returns {"raw": AIMessage, "parsed": model, "parsing_error": ...}
        raw_msg = result.get("raw") if isinstance(result, dict) else None
        parsed = result.get("parsed") if isinstance(result, dict) else result
        parsing_error = result.get("parsing_error") if isinstance(result, dict) else None

        if parsing_error is not None:
            log.warning(
                "Structured output parsing error for %s: %s",
                schema.__name__, parsing_error,
            )

        # Track tokens from the raw AIMessage
        if raw_msg is not None:
            usage = getattr(raw_msg, "usage_metadata", None)
            if usage:
                in_tok = usage.get("input_tokens", 0)
                out_tok = usage.get("output_tokens", 0)
                get_token_tracker().add(in_tok, out_tok)
                log.debug("Structured tokens: input=%d, output=%d", in_tok, out_tok)

        return parsed

    @staticmethod
    def _strip_markdown_fences(text: str) -> str:
        """Strip markdown code fences that LLMs sometimes wrap around code output."""
        text = re.sub(r"^```(?:systemverilog|sv|verilog)?\s*\n", "", text, flags=re.MULTILINE)
        text = re.sub(r"\n```\s*$", "", text, flags=re.MULTILINE)
        return text.strip()

    @staticmethod
    def load_prompt(name: str) -> str:
        """Load a prompt template from the prompts directory.

        Parameters
        ----------
        name:
            Prompt file stem (e.g. ``"spec_preprocess"`` loads
            ``prompts/spec_preprocess.md``).

        Returns
        -------
        str
            Prompt template text with ``{placeholders}``.
        """
        path = _PROMPTS_DIR / f"{name}.md"
        if not path.exists():
            log.warning("Prompt file not found: %s — using empty prompt.", path)
            return ""
        return path.read_text()

