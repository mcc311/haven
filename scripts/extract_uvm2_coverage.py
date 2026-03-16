#!/usr/bin/env python3
"""Extract coverage from UVM² URG reports into a unified JSON file.

Parses the same URG HTML output that HAVEN's urg_utils.py handles.
Accumulates results into results/uvm2_baseline/coverage_results.json.

Usage:
    python3 scripts/extract_uvm2_coverage.py aes_core --report-dir path/to/urgReport
    python3 scripts/extract_uvm2_coverage.py aes_core --failed  # record compile failure
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = PROJECT_ROOT / "results" / "uvm2_baseline" / "coverage_results.json"


def parse_urg_hierarchy_html(report_dir: Path) -> dict:
    """Parse urgReport/hierarchy.html for coverage percentages.

    Looks for the DUT row (containing 'Top', 'dut', or 'uut' in name)
    and extracts SCORE, LINE, COND, TOGGLE, FSM, BRANCH columns.
    """
    html_file = report_dir / "hierarchy.html"
    if not html_file.exists():
        # Try dashboard.html or modinfo.html
        for alt in ["dashboard.html", "grp_hier.html"]:
            alt_path = report_dir / alt
            if alt_path.exists():
                html_file = alt_path
                break
        else:
            return {"error": f"No hierarchy.html found in {report_dir}"}

    text = html_file.read_text(errors="replace")

    # Use regex to find the DUT row — look for rows with coverage data
    # URG hierarchy.html has rows like:
    #   name:xxx SCORE:yy% LINE:yy% COND:yy% TOGGLE:yy% FSM:yy% BRANCH:yy%
    # But we may also need to parse the actual HTML table

    result = {}

    # Strategy 1: Try to parse from extracted_coverage_data.txt format
    # (UVM²'s py_hir.py creates this)
    extracted = report_dir.parent / "extracted_coverage_data.txt"
    if not extracted.exists():
        # Try the UVM2 root location
        extracted = report_dir.parent.parent.parent / "auto_coverage" / "extracted_coverage_data.txt"

    # Strategy 2: Parse hierarchy.html directly with BeautifulSoup-like regex
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(text, "html.parser")
        rows = soup.find_all(
            "tr", attrs={"data-tt-id": lambda x: x and x != "hierarchyTable_root"}
        )
        for row in rows:
            a_tag = row.find("a")
            if not a_tag:
                continue
            name = a_tag.text.strip()
            if any(kw in name for kw in ["Top", "dut", "uut", "DUT"]):
                tds = row.find_all("td")
                if len(tds) >= 7:
                    vals = [td.text.strip().replace("%", "") for td in tds[1:7]]
                    try:
                        result = {
                            "total": float(vals[0]) if vals[0] not in ("", "-", "N/A") else None,
                            "line": float(vals[1]) if vals[1] not in ("", "-", "N/A") else None,
                            "cond": float(vals[2]) if vals[2] not in ("", "-", "N/A") else None,
                            "toggle": float(vals[3]) if vals[3] not in ("", "-", "N/A") else None,
                            "fsm": float(vals[4]) if vals[4] not in ("", "-", "N/A") else None,
                            "branch": float(vals[5]) if vals[5] not in ("", "-", "N/A") else None,
                        }
                        return result
                    except (ValueError, IndexError):
                        pass
    except ImportError:
        pass

    # Strategy 3: Regex-based HTML parsing (no BeautifulSoup)
    # Look for table cells after anchor tags containing Top/dut/uut
    pattern = re.compile(
        r'<a[^>]*>([^<]*(?:Top|dut|uut|DUT)[^<]*)</a>.*?'
        r'<td[^>]*>([\d.]+)%?</td>\s*'
        r'<td[^>]*>([\d.]+)%?</td>\s*'
        r'<td[^>]*>([\d.]+)%?</td>\s*'
        r'<td[^>]*>([\d.]+)%?</td>\s*'
        r'<td[^>]*>([\d.]+|-)%?</td>\s*'
        r'<td[^>]*>([\d.]+)%?</td>',
        re.DOTALL,
    )
    match = pattern.search(text)
    if match:
        def safe_float(s):
            try:
                return float(s)
            except (ValueError, TypeError):
                return None

        result = {
            "total": safe_float(match.group(2)),
            "line": safe_float(match.group(3)),
            "cond": safe_float(match.group(4)),
            "toggle": safe_float(match.group(5)),
            "fsm": safe_float(match.group(6)),
            "branch": safe_float(match.group(7)),
        }
        return result

    # Strategy 4: Parse text report (urgReport/modinfo.txt)
    txt_file = report_dir / "modinfo.txt"
    if txt_file.exists():
        txt = txt_file.read_text(errors="replace")
        # Look for overall coverage line
        for line in txt.split("\n"):
            if "TOTAL" in line.upper() or "OVERALL" in line.upper():
                numbers = re.findall(r"(\d+\.\d+)", line)
                if numbers:
                    result["total"] = float(numbers[0])
                    return result

    return {"error": "Could not parse coverage from URG report", "report_dir": str(report_dir)}


def load_results(output_path: Path) -> dict:
    if output_path.exists():
        try:
            return json.loads(output_path.read_text())
        except json.JSONDecodeError:
            return {}
    return {}


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract UVM² coverage results")
    parser.add_argument("design", help="Design module name (e.g., aes_core)")
    parser.add_argument("--report-dir", type=Path, default=None,
                        help="Path to URG report directory")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT,
                        help="Output JSON file (accumulative)")
    parser.add_argument("--failed", action="store_true",
                        help="Record design as failed (0% coverage)")
    args = parser.parse_args()

    results = load_results(args.output)

    if args.failed:
        results[args.design] = {
            "total": 0.0,
            "status": "failed",
            "line": None, "cond": None, "toggle": None, "fsm": None, "branch": None,
        }
    else:
        report_dir = args.report_dir
        if report_dir is None:
            report_dir = PROJECT_ROOT / "results" / "uvm2_baseline" / "module" / args.design / "coverage_report"

        cov = parse_urg_hierarchy_html(report_dir)
        cov["status"] = "error" if "error" in cov else "ok"
        results[args.design] = cov

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2))

    # Print summary
    entry = results[args.design]
    total = entry.get("total")
    status = entry.get("status", "unknown")
    if total is not None:
        print(f"{args.design}: {total:.1f}% ({status})")
    else:
        print(f"{args.design}: N/A ({status})")


if __name__ == "__main__":
    main()
