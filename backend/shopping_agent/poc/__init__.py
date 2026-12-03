"""The Phase A connector PoC kit: measure a source against gates A1-A3 before proposing a rollout."""

from .config import ConfigError, Gates, load_gates, load_queries, parse_map
from .run import FeasibilityReport, GateVerdict, QueryResult, render_markdown, report_to_dict, run_poc

__all__ = [
    "ConfigError",
    "FeasibilityReport",
    "GateVerdict",
    "Gates",
    "QueryResult",
    "load_gates",
    "load_queries",
    "parse_map",
    "render_markdown",
    "report_to_dict",
    "run_poc",
]
