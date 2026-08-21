"""In-process telemetry simulator for the Leafy Digital Twin.

Designed to showcase MongoDB Atlas time-series throughput when compared to
single-purpose TSDBs. Default tick interval is 1 millisecond per asset — at
six assets that's a sustained ~6,000 documents/sec into one MongoDB time
series collection, batched via `insert_many` every 100 ms.

Controlled via the FastAPI app:
    POST /api/sim/start    {intervalMs: 1.0}
    POST /api/sim/stop
    GET  /api/sim/status

Drift is **wall-clock driven** (not tick-driven), so the storyline plays at
roughly the same speed regardless of the tick rate you pick — only the
write-rate to MongoDB changes.
"""

from __future__ import annotations

import math
import random
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from db import events, telemetry_ts, twins
from risk_scorer import score_twin


# Tick safety cap so we never accidentally generate millions of samples at once
# if the system was paused.
MAX_TICKS_PER_LOOP = 2000
FLUSH_INTERVAL_S = 0.1            # batch writes to Atlas every 100ms
SCORE_INTERVAL_S = 0.4            # re-score risk + update twin every 400ms
RATE_WINDOW_S = 2.0               # window for computing writes/sec


# ---------------------------------------------------------------------------
# Baseline "fresh start" metrics per asset type — used to reset the storyline.
# ---------------------------------------------------------------------------
BASELINES: Dict[str, Dict[str, Any]] = {
    "welding_robot": {
        "spindle_temp_c": 62.0,
        "vibration_axis2_mm_s": 3.0,
        "current_a": 18.0,
        "weld_quality_index": 0.98,
        "cycles_today": 0,
    },
    "paint_booth": {
        "inlet_temp_c": 23.0,
        "setpoint_temp_c": 23.0,
        "humidity_pct": 63.0,
        "airflow_cmh": 47800,
        "fluid_pressure_kpa": 285,
        "energy_kwh_15m": 140.0,
        "defect_rate_15m": 0.02,
    },
    "conveyor": {
        "motor_current_a": 24.0,
        "speed_m_min": 12.0,
        "drive_temp_c": 70.0,
        "errorCode": None,
        "tension_n": 1200,
    },
    "cnc": {
        "spindle_load_pct": 70.0,
        "spindle_temp_c": 54.0,
        "acoustic_index": 0.45,
        "tool_id": "T-117",
        "tool_minutes_run": 200.0,
        "coolant_pressure_kpa": 330,
    },
    "agv": {
        "battery_pct": 80.0,
        "battery_efficiency_idx": 0.95,
        "speed_m_s": 1.4,
        "payload_kg": 220,
        "trips_today": 0,
    },
    "inspection_station": {
        "inspections_15m": 45,
        "defect_rate_15m": 0.02,
        "top_defect": "orange_peel_left_rear_quarter",
        "lighting_lux": 1180,
    },
}


# ---------------------------------------------------------------------------
# Public helper — reset every twin to its healthy baseline. Callable outside
# the simulator so app.py can also invoke it on startup (fresh page load) and
# after simulator stop (repeatable demo).
# ---------------------------------------------------------------------------

def reset_twins_to_baseline() -> Dict[str, Any]:
    """Force every twin into its healthy baseline metrics + rescore.

    Also wipes any simulator-generated events (`EVT-*`) so a fresh start has a
    clean event feed. Historical incident records (`INC-*`) are preserved.

    Returns a summary dict for the caller to log/display.
    """
    twin_docs = list(twins().find({}, {"_id": 1, "type": 1}))
    reset_count = 0
    for t in twin_docs:
        baseline = BASELINES.get(t["type"], {})
        if not baseline:
            continue
        risk_block = score_twin(t["type"], baseline)
        update: Dict[str, Any] = {
            "currentState.lastTelemetryAt": datetime.now(timezone.utc),
            "currentState.metrics": baseline,
            "currentState.status": "running",
            "predictedRisk": risk_block["predictedRisk"],
        }
        if risk_block.get("recommendedAction"):
            update["recommendedAction"] = risk_block["recommendedAction"]
        twins().update_one({"_id": t["_id"]}, {"$set": update})
        reset_count += 1

    # Wipe simulator-generated events (keep INC-*, EVT-AI-*, and EVT-ACK-* which
    # represent AI-authored actions and technician acknowledgements that we want
    # visible across sim start/stop cycles).
    try:
        n_evt = events().delete_many({
            "_id": {"$regex": "^EVT-(?!AI-|ACK-)"}
        }).deleted_count
    except Exception:
        n_evt = 0

    return {"twinsReset": reset_count, "eventsCleared": n_evt}


def _gen_metrics(asset_type: str, t: float, asset_id: str = "") -> Dict[str, Any]:
    """Generate one tick of telemetry. `t` is wall-clock seconds since sim start.

    Narrative: the plant is healthy. **Only WELD-A12 develops a subtle
    bearing-wear pattern** — that's the predictive-monitoring win. Every other
    asset jitters around its normal baseline. After ~60 s WELD-A12 crosses
    critical risk and the twin alerts the operator, who hasn't seen anything
    obvious on the line yet. That's the demo moment.
    """
    # ---------------- WELD-A12: the hero (only failing asset) -----------------
    if asset_type == "welding_robot" and asset_id == "WELD-A12":
        # Vibration ramps from 3.0 -> 5.5 mm/s over ~2.5 s so the operator sees
        # the alert within the first few seconds of starting the simulation.
        # Scorer: (vib - 3.0) / 2.5
        #   t=1.0 s -> vib=4.0  -> risk 0.40 (medium border, amber)
        #   t=1.5 s -> vib=4.5  -> risk 0.60 (medium/high border)
        #   t=2.0 s -> vib=5.0  -> risk 0.80 (high)
        #   t=2.5 s -> vib=5.5  -> risk 1.00 (CRITICAL, auto-alert fires)
        vib = min(5.5, 3.0 + t * 1.0) + random.gauss(0, 0.03)
        return {
            "spindle_temp_c": round(62.0 + 0.5 * math.sin(t / 8) + random.gauss(0, 0.2), 2),
            "vibration_axis2_mm_s": round(vib, 3),
            "current_a": round(18.0 + random.gauss(0, 0.3), 2),
            "cycles_today": int(t * 2),
            "weld_quality_index": round(max(0.93, 0.98 - max(0.0, vib - 4.5) * 0.015), 3),
        }

    # ---------------- Everything else stays healthy --------------------------
    if asset_type == "welding_robot":
        # Other welding robots are fine: stable vibration with normal jitter.
        return {
            "spindle_temp_c": round(61.5 + 0.5 * math.sin(t / 8) + random.gauss(0, 0.2), 2),
            "vibration_axis2_mm_s": round(3.05 + random.gauss(0, 0.04), 3),
            "current_a": round(18.0 + random.gauss(0, 0.3), 2),
            "cycles_today": int(t * 2),
            "weld_quality_index": round(0.978 + random.gauss(0, 0.003), 3),
        }
    if asset_type == "paint_booth":
        # Healthy: inlet stays right at the 23 °C setpoint with tiny noise.
        return {
            "inlet_temp_c": round(23.0 + random.gauss(0, 0.15), 2),
            "setpoint_temp_c": 23.0,
            "humidity_pct": round(63.0 + random.gauss(0, 0.6), 1),
            "airflow_cmh": int(47800 + random.gauss(0, 180)),
            "fluid_pressure_kpa": int(285 + random.gauss(0, 4)),
            "energy_kwh_15m": round(140.0 + random.gauss(0, 2.0), 1),
            "defect_rate_15m": round(max(0.01, 0.018 + random.gauss(0, 0.002)), 4),
        }
    if asset_type == "conveyor":
        # Healthy: motor current bounces around its 24 A baseline; no trip.
        cur = 24.0 + random.gauss(0, 0.4)
        return {
            "motor_current_a": round(cur, 2),
            "speed_m_min": round(12.0 + random.gauss(0, 0.08), 2),
            "drive_temp_c": round(70.0 + random.gauss(0, 0.3), 1),
            "errorCode": None,
            "tension_n": int(1200 + random.gauss(0, 25)),
        }
    if asset_type == "cnc":
        # Healthy: acoustic-emission well below the wear threshold.
        return {
            "spindle_load_pct": round(70.0 + random.gauss(0, 1.5), 1),
            "spindle_temp_c": round(54.0 + random.gauss(0, 0.4), 2),
            "acoustic_index": round(0.48 + random.gauss(0, 0.01), 3),
            "tool_id": "T-117",
            "tool_minutes_run": round(200.0 + t / 60.0, 1),
            "coolant_pressure_kpa": int(330 + random.gauss(0, 5)),
        }
    if asset_type == "agv":
        # Healthy: very slow background battery fade — stays in low risk band.
        eff = max(0.91, 0.95 - t / 6000.0)
        return {
            "battery_pct": round(max(40.0, 80.0 - t / 12.0), 1),
            "battery_efficiency_idx": round(eff, 4),
            "speed_m_s": round(1.4 + random.gauss(0, 0.05), 2),
            "payload_kg": int(220 + random.gauss(0, 5)),
            "trips_today": int(t / 8.0),
        }
    if asset_type == "inspection_station":
        # Healthy: low, stable defect rate.
        return {
            "inspections_15m": int(45 + random.gauss(0, 2)),
            "defect_rate_15m": round(max(0.01, 0.018 + random.gauss(0, 0.002)), 4),
            "top_defect": "orange_peel_left_rear_quarter",
            "lighting_lux": int(1180 + random.gauss(0, 20)),
        }
    return {}


# ---------------------------------------------------------------------------
class Simulator:
    """Thread-safe in-process simulator. One instance per process (`SIM`)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._running = False

        # Public stats exposed via /api/sim/status
        self._stats: Dict[str, Any] = {
            "running": False,
            "intervalMs": 1.0,
            "startedAt": None,
            "elapsedSec": 0.0,
            "writesTotal": 0,
            "writesPerSec": 0.0,
            "lastFlushAt": None,
            "assetCount": 0,
        }

    # ----- public API --------------------------------------------------------

    def start(self, interval_ms: float = 1.0) -> Dict[str, Any]:
        # Pre-count the twin roster so the HTTP response carries the real number
        # rather than the placeholder 0. The background thread will overwrite this
        # after its own snapshot, but the initial value is what the UI sees first.
        try:
            asset_count = twins().estimated_document_count()
        except Exception:
            asset_count = 0

        with self._lock:
            if self._running:
                return dict(self._stats)
            interval_ms = max(0.1, min(5000.0, float(interval_ms)))
            self._stop.clear()
            self._stats = {
                "running": True,
                "intervalMs": interval_ms,
                "startedAt": datetime.now(timezone.utc).isoformat(),
                "elapsedSec": 0.0,
                "writesTotal": 0,
                "writesPerSec": 0.0,
                "lastFlushAt": None,
                "assetCount": asset_count,
            }
            self._thread = threading.Thread(
                target=self._run, name="sim-loop", daemon=True
            )
            self._thread.start()
            self._running = True
            return dict(self._stats)

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            if not self._running:
                return dict(self._stats)
            self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        with self._lock:
            self._running = False
            self._stats["running"] = False
        # Snap the plant back to a healthy baseline so hitting "Stop" gives a
        # clean stage for the next run of the demo.
        try:
            reset_twins_to_baseline()
        except Exception as e:
            print(f"[sim] baseline reset after stop failed: {e}")
        with self._lock:
            return dict(self._stats)

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._stats)

    # ----- internals ---------------------------------------------------------

    def _reset_baseline(self, twin_meta: Dict[str, Dict[str, Any]]) -> None:
        """Reset every twin to its 'fresh start' baseline and clear simulator-
        generated events from prior runs so each Start gives a clean storyline.

        Delegates to the module-level reset so the same logic is used at app
        startup (via lifespan) and at sim stop.
        """
        reset_twins_to_baseline()

    def _emit_event(
        self,
        asset_id: str,
        meta: Dict[str, Any],
        metrics: Dict[str, Any],
        score: float,
        severity: str,
        kind: str,
    ) -> None:
        ev_id = f"EVT-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}-{asset_id}"
        summary = (
            f"{meta['type'].replace('_', ' ').title()} {asset_id} crossed {severity} risk "
            f"({score:.2f})."
        )
        try:
            events().insert_one(
                {
                    "_id": ev_id,
                    "ts": datetime.now(timezone.utc),
                    "assetId": asset_id,
                    "line": meta.get("line"),
                    "severity": severity,
                    "kind": kind,
                    "summary": summary,
                    "metrics": metrics,
                    "status": "open",
                    "linkedWorkOrder": None,
                }
            )
        except Exception as e:
            print(f"[sim] event emit failed: {e}")

    def _run(self) -> None:
        # Snapshot twin metadata
        twin_docs = list(twins().find({}, {"_id": 1, "type": 1, "line": 1}))
        twin_meta: Dict[str, Dict[str, Any]] = {
            t["_id"]: {"type": t["type"], "line": t.get("line", "")} for t in twin_docs
        }
        with self._lock:
            self._stats["assetCount"] = len(twin_meta)

        if not twin_meta:
            print("[sim] no twins found; aborting")
            return

        self._reset_baseline(twin_meta)

        interval_s = self._stats["intervalMs"] / 1000.0
        sim_start = time.perf_counter()
        next_tick_at = sim_start

        buffer: List[Dict[str, Any]] = []
        last_flush = sim_start
        last_score = sim_start
        last_metrics: Dict[str, Dict[str, Any]] = {tid: {} for tid in twin_meta}
        prev_risk: Dict[str, float] = {tid: 0.0 for tid in twin_meta}
        rate_window: List[tuple] = []  # (perf_counter, n_written)

        # Conveyor-trip event flag so we don't emit it repeatedly.
        emitted_trip: Dict[str, bool] = {tid: False for tid in twin_meta}

        while not self._stop.is_set():
            now = time.perf_counter()
            t_elapsed = now - sim_start

            # ----- Generate any missed ticks ---------------------------------
            ticks = 0
            while next_tick_at <= now and ticks < MAX_TICKS_PER_LOOP:
                tick_t = t_elapsed - (next_tick_at - now) if False else t_elapsed
                ticks += 1
                tick_dt = datetime.now(timezone.utc)
                for asset_id, meta in twin_meta.items():
                    m = _gen_metrics(meta["type"], tick_t, asset_id)
                    buffer.append(
                        {
                            "ts": tick_dt,
                            "asset": {
                                "id": asset_id,
                                "line": meta["line"],
                                "type": meta["type"],
                            },
                            "metrics": m,
                        }
                    )
                    last_metrics[asset_id] = m
                next_tick_at += interval_s
                if now - next_tick_at > 0.5:
                    # Lagging too far behind — snap forward
                    next_tick_at = now

            # ----- Flush buffer ---------------------------------------------
            if buffer and (now - last_flush) >= FLUSH_INTERVAL_S:
                n = len(buffer)
                try:
                    telemetry_ts().insert_many(buffer, ordered=False)
                except Exception as e:
                    print(f"[sim] insert_many failed: {e}")
                buffer.clear()

                rate_window.append((now, n))
                rate_window = [(t, c) for t, c in rate_window if now - t <= RATE_WINDOW_S]
                if len(rate_window) >= 2:
                    total = sum(c for _, c in rate_window)
                    span = rate_window[-1][0] - rate_window[0][0]
                    wps = total / span if span > 0.01 else 0.0
                else:
                    wps = 0.0

                with self._lock:
                    self._stats["writesTotal"] += n
                    self._stats["writesPerSec"] = round(wps, 1)
                    self._stats["elapsedSec"] = round(t_elapsed, 1)
                    self._stats["lastFlushAt"] = datetime.now(timezone.utc).isoformat()

                last_flush = now

            # ----- Score + twin state + events ------------------------------
            if (now - last_score) >= SCORE_INTERVAL_S and any(last_metrics.values()):
                for asset_id, meta in twin_meta.items():
                    metrics = last_metrics.get(asset_id) or {}
                    if not metrics:
                        continue
                    risk_block = score_twin(meta["type"], metrics)
                    score = float(risk_block["predictedRisk"]["score"])

                    update = {
                        "currentState.lastTelemetryAt": datetime.now(timezone.utc),
                        "currentState.metrics": metrics,
                        "predictedRisk": risk_block["predictedRisk"],
                    }
                    if risk_block.get("recommendedAction"):
                        update["recommendedAction"] = risk_block["recommendedAction"]
                    if meta["type"] == "conveyor" and metrics.get("errorCode"):
                        update["currentState.status"] = "fault"
                    try:
                        twins().update_one({"_id": asset_id}, {"$set": update})
                    except Exception as e:
                        print(f"[sim] twin update failed for {asset_id}: {e}")

                    # ----- Rising-edge event emission -----
                    prev = prev_risk.get(asset_id, 0.0)
                    if prev < 0.85 <= score:
                        self._emit_event(asset_id, meta, metrics, score, "critical", "predicted_failure")
                    elif prev < 0.65 <= score:
                        self._emit_event(asset_id, meta, metrics, score, "high", "predicted_failure")
                    prev_risk[asset_id] = score

                    # Conveyor trip event (one-shot)
                    if (
                        meta["type"] == "conveyor"
                        and metrics.get("errorCode")
                        and not emitted_trip.get(asset_id)
                    ):
                        self._emit_event(asset_id, meta, metrics, score, "critical", "fault")
                        emitted_trip[asset_id] = True

                last_score = now

            # Yield CPU; keeps the loop tight without burning a core.
            time.sleep(0.0005)

        # Final flush on stop
        if buffer:
            try:
                telemetry_ts().insert_many(buffer, ordered=False)
                with self._lock:
                    self._stats["writesTotal"] += len(buffer)
            except Exception:
                pass


SIM = Simulator()
