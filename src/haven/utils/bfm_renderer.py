"""BFM template renderer — produces standalone SV modules from BFMConfig."""

from __future__ import annotations

import logging
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from haven.dsl.schema import BFMConfig

log = logging.getLogger(__name__)

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


class BFMRenderer:
    """Render protocol BFM modules from Jinja2 templates."""

    def __init__(self, templates_dir: Path | None = None) -> None:
        tdir = templates_dir or _TEMPLATES_DIR
        self.env = Environment(
            loader=FileSystemLoader(str(tdir)),
            keep_trailing_newline=True,
            trim_blocks=True,
            lstrip_blocks=True,
        )

    def render(self, bfm: BFMConfig) -> str:
        """Render a single BFM module to SystemVerilog.

        Parameters
        ----------
        bfm:
            BFM configuration with protocol, signal mapping, and params.

        Returns
        -------
        str
            Complete SystemVerilog module source code.
        """
        template_name = f"bfm/bfm_{bfm.protocol}.sv.j2"
        template = self.env.get_template(template_name)
        rendered = template.render(
            signals=bfm.signals,
            params=bfm.params,
        )
        log.info("Rendered BFM: %s", bfm.protocol)
        return rendered

    def render_all(self, bfm_configs: list[BFMConfig]) -> dict[str, str]:
        """Render all BFM modules.

        Returns
        -------
        dict[str, str]
            Mapping of ``bfm_{protocol}`` → rendered SV code.
        """
        result = {}
        for bfm in bfm_configs:
            key = f"bfm_{bfm.protocol}"
            # Disambiguate if multiple BFMs of the same protocol
            if key in result:
                idx = 2
                while f"{key}_{idx}" in result:
                    idx += 1
                key = f"{key}_{idx}"
            result[key] = self.render(bfm)
        return result
