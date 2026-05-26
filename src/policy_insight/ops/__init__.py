from __future__ import annotations

from typing import TYPE_CHECKING, Any

__all__ = [
    "PressureProbeReport",
    "ReleaseCheckReport",
    "ReleaseCheckStepResult",
    "UATCheckResult",
    "UATSmokeReport",
    "format_pressure_probe_report",
    "format_release_check_report",
    "format_uat_smoke_report",
    "run_release_check",
    "run_pressure_probe",
    "run_runtime_probe",
    "run_uat_smoke",
]

if TYPE_CHECKING:
    from policy_insight.ops.release_check import (
        ReleaseCheckReport,
        ReleaseCheckStepResult,
        format_release_check_report,
        run_release_check,
    )
    from policy_insight.ops.run_pressure_probe import (
        PressureProbeReport,
        format_pressure_probe_report,
        run_pressure_probe,
    )
    from policy_insight.ops.run_runtime_probe import run_runtime_probe
    from policy_insight.ops.run_uat_smoke import (
        UATCheckResult,
        UATSmokeReport,
        format_uat_smoke_report,
        run_uat_smoke,
    )


def __getattr__(name: str) -> Any:
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    from policy_insight.ops.release_check import (
        ReleaseCheckReport,
        ReleaseCheckStepResult,
        format_release_check_report,
        run_release_check,
    )
    from policy_insight.ops.run_pressure_probe import (
        PressureProbeReport,
        format_pressure_probe_report,
        run_pressure_probe,
    )
    from policy_insight.ops.run_runtime_probe import run_runtime_probe
    from policy_insight.ops.run_uat_smoke import (
        UATCheckResult,
        UATSmokeReport,
        format_uat_smoke_report,
        run_uat_smoke,
    )

    return {
        "PressureProbeReport": PressureProbeReport,
        "ReleaseCheckReport": ReleaseCheckReport,
        "ReleaseCheckStepResult": ReleaseCheckStepResult,
        "UATCheckResult": UATCheckResult,
        "UATSmokeReport": UATSmokeReport,
        "format_pressure_probe_report": format_pressure_probe_report,
        "format_release_check_report": format_release_check_report,
        "format_uat_smoke_report": format_uat_smoke_report,
        "run_release_check": run_release_check,
        "run_pressure_probe": run_pressure_probe,
        "run_runtime_probe": run_runtime_probe,
        "run_uat_smoke": run_uat_smoke,
    }[name]
