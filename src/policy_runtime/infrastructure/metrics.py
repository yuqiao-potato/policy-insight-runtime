from collections import defaultdict
import re
from threading import Lock


_COUNTERS: defaultdict[str, int] = defaultdict(int)
_LOCK = Lock()
_PROM_METRIC_NAME_RE = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")


def record_runtime_counter(name: str, value: int = 1) -> None:
    if not _PROM_METRIC_NAME_RE.match(name):
        raise ValueError("invalid metric name")
    with _LOCK:
        _COUNTERS[name] += value


def render_metrics_text() -> str:
    with _LOCK:
        items = sorted(_COUNTERS.items())

    lines: list[str] = []
    for name, value in items:
        lines.append(f"# TYPE {name} counter")
        lines.append(f"{name} {value}")

    return "\n".join(lines) + ("\n" if lines else "")


def reset_runtime_metrics() -> None:
    with _LOCK:
        _COUNTERS.clear()
