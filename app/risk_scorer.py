"""Lightweight rule-based risk scorer.

In production this would be a SageMaker / Bedrock endpoint. For the demo we use
deterministic rules that map current twin metrics into a [0, 1] risk score and a
recommended action. The patterns intentionally mirror the storyline in the README.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Tuple


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def score_welding_robot(metrics: Dict[str, Any]) -> Tuple[float, str, Dict[str, Any]]:
    vib = float(metrics.get("vibration_axis2_mm_s", 0.0))
    # Rises sharply above 4.0; 5.0 is the manual threshold.
    score = _clamp((vib - 3.0) / 2.5)
    top_factor = "axis2_vibration_drift"
    action = {
        "action": "replace_axis2_bearing_kit",
        "partNumber": "FANUC-BRG-A2-9921",
        "estDowntimeMin": 45,
        "confidence": _clamp(0.5 + score * 0.4),
        "evidence": [
            {"type": "incident", "id": "INC-2025-03-14-A07"},
            {"type": "manual", "id": "MAN-FANUC-R2000-CH7", "section": "7.4.2"},
        ],
    }
    return score, top_factor, action


def score_paint_booth(metrics: Dict[str, Any]) -> Tuple[float, str, Dict[str, Any]]:
    inlet = float(metrics.get("inlet_temp_c", 23.0))
    sp = float(metrics.get("setpoint_temp_c", 23.0))
    drift = abs(sp - inlet)
    score = _clamp((drift - 1.0) / 4.0)
    top_factor = "inlet_temperature_drift"
    action = {
        "action": "adjust_inlet_temp_setpoint",
        "deltaCelsius": round(sp - inlet, 2),
        "estDowntimeMin": 0,
        "confidence": _clamp(0.5 + score * 0.3),
        "evidence": [
            {"type": "sop", "id": "SOP-PAINT-09", "section": "Booth Climate Recovery"},
            {"type": "incident", "id": "INC-2025-11-02-B2"},
        ],
    }
    return score, top_factor, action


def score_conveyor(metrics: Dict[str, Any]) -> Tuple[float, str, Dict[str, Any]]:
    current = float(metrics.get("motor_current_a", 0.0))
    err = metrics.get("errorCode")
    # Baseline ~22A; trip at 40A.
    if err:
        score = 0.95
    else:
        score = _clamp((current - 22.0) / 18.0)
    top_factor = "motor_overcurrent_trend"
    action = {
        "action": "lubricate_drive_chain_and_reduce_accel_ramp",
        "estDowntimeMin": 25,
        "confidence": _clamp(0.55 + score * 0.3),
        "evidence": [
            {"type": "incident", "id": "INC-2024-08-19-C3"},
            {"type": "manual", "id": "MAN-DAIFUKU-PR3", "section": "5.2"},
        ],
    }
    return score, top_factor, action


def score_cnc(metrics: Dict[str, Any]) -> Tuple[float, str, Dict[str, Any]]:
    acoustic = float(metrics.get("acoustic_index", 0.4))
    score = _clamp((acoustic - 0.5) / 0.3)
    top_factor = "tool_wear_acoustic_signature"
    action = {
        "action": "swap_insert_next_break",
        "partNumber": "DMG-INSERT-T117",
        "estDowntimeMin": 10,
        "confidence": _clamp(0.5 + score * 0.3),
        "evidence": [{"type": "manual", "id": "MAN-DMG-NHX5000", "section": "4.1.3"}],
    }
    return score, top_factor, action


def score_agv(metrics: Dict[str, Any]) -> Tuple[float, str, Dict[str, Any]]:
    eff = float(metrics.get("battery_efficiency_idx", 0.95))
    score = _clamp((0.9 - eff) / 0.08)
    top_factor = "battery_efficiency_fade"
    action = {
        "action": "schedule_battery_swap_within_7d",
        "partNumber": "MI9-BATT-A",
        "estDowntimeMin": 20,
        "confidence": _clamp(0.45 + score * 0.3),
        "evidence": [{"type": "sop", "id": "SOP-AGV-04", "section": "Battery Swap Procedure"}],
    }
    return score, top_factor, action


def score_inspection_station(
    metrics: Dict[str, Any],
) -> Tuple[float, str, Dict[str, Any]]:
    rate = float(metrics.get("defect_rate_15m", 0.02))
    score = _clamp((rate - 0.03) / 0.05)
    top_factor = "defect_rate_uptick"
    action = {
        "action": "trace_upstream_paint_booth_2_and_adjust",
        "estDowntimeMin": 0,
        "confidence": _clamp(0.5 + score * 0.3),
        "evidence": [{"type": "incident", "id": "INC-2025-11-02-B2"}],
    }
    return score, top_factor, action


_SCORERS = {
    "welding_robot": score_welding_robot,
    "paint_booth": score_paint_booth,
    "conveyor": score_conveyor,
    "cnc": score_cnc,
    "agv": score_agv,
    "inspection_station": score_inspection_station,
}


def label_for(score: float) -> str:
    if score >= 0.85:
        return "critical"
    if score >= 0.65:
        return "high"
    if score >= 0.4:
        return "medium"
    return "low"


def predicted_window_hours(score: float) -> Dict[str, int]:
    if score >= 0.85:
        return {"hoursMin": 0, "hoursMax": 4}
    if score >= 0.65:
        return {"hoursMin": 24, "hoursMax": 96}
    if score >= 0.4:
        return {"hoursMin": 96, "hoursMax": 336}
    return {"hoursMin": 336, "hoursMax": 720}


def score_twin(asset_type: str, metrics: Dict[str, Any]) -> Dict[str, Any]:
    """Return predictedRisk + recommendedAction blocks for one twin."""
    scorer = _SCORERS.get(asset_type)
    if scorer is None:
        return {
            "predictedRisk": {
                "score": 0.0,
                "label": "low",
                "topFactor": "unknown",
                "predictedFailureWindow": predicted_window_hours(0.0),
                "modelVersion": "rule-1.0",
                "scoredAt": datetime.now(timezone.utc).isoformat(),
            },
            "recommendedAction": None,
        }

    score, top_factor, action = scorer(metrics)
    now = datetime.now(timezone.utc)
    suggested_window = (now + timedelta(hours=24)).isoformat()
    action["suggestedWindow"] = suggested_window

    return {
        "predictedRisk": {
            "score": round(score, 3),
            "label": label_for(score),
            "topFactor": top_factor,
            "predictedFailureWindow": predicted_window_hours(score),
            "modelVersion": "rule-1.0",
            "scoredAt": now.isoformat(),
        },
        "recommendedAction": action,
    }
