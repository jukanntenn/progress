"""Observability facade.

Call sites import from here: ``report_severe``, ``observe_span``,
``mark_span_outcome``, ``record_business_event``, ``observe_gauge``,
``instrument_fastapi_app``, ``scrub_secrets`` and ``register_secrets``. The backends are wired by
the telemetry rows in ``progress.runtime.telemetry``, the only module
outside this package that imports the setup functions from the submodules.

Note: the local ``logging`` submodule shadows stdlib ``logging`` inside this
package.
"""

from progress.observability.bugsink import report_severe
from progress.observability.metrics import (
    mark_span_outcome,
    observe_gauge,
    observe_span,
    record_business_event,
)
from progress.observability.scrub import register_secrets, scrub_secrets
from progress.observability.telemetry import instrument_fastapi_app

__all__ = [
    "instrument_fastapi_app",
    "mark_span_outcome",
    "observe_gauge",
    "observe_span",
    "record_business_event",
    "register_secrets",
    "report_severe",
    "scrub_secrets",
]
