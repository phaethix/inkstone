"""comic-native, app-local evaluation of one inkstone run.

The metrics read artifacts a run already wrote, never a public benchmark and
never a model. A metric with nothing to read is ``absent``, never a pass.
"""

from core.eval.metrics import Metric
from core.eval.report import (
    EvalError,
    EvalReport,
    evaluate,
    evaluate_agent_run,
    evaluate_project_run,
)

__all__ = [
    "EvalError",
    "EvalReport",
    "Metric",
    "evaluate",
    "evaluate_agent_run",
    "evaluate_project_run",
]
