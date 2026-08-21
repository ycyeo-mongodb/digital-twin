# Sample Chatbot Transcripts

These are scripted, realistic conversations that show how the orchestrator combines structured Mongo queries, vector search, and Bedrock reasoning. Use them verbatim during the demo if a question lands flat.

---

## Q1. Which assets are most likely to fail in the next 7 days?

**Tools called by the orchestrator:**
1. `query_twins({ riskGte: 0.6, sortBy: "predictedRisk.score", limit: 10 })`
2. (no vector search needed)

**Answer:**

> Five assets currently have a high or critical predicted risk within the next 7 days:
>
> | Rank | Asset | Type | Risk | Top factor | Predicted window |
> |---|---|---|---|---|---|
> | 1 | **CONV-C3** | Conveyor | 0.91 critical | Motor overcurrent trend | 0–1 h (already tripped) |
> | 2 | **WELD-A12** | Welding robot | 0.78 high | Axis-2 vibration drift | 48–96 h |
> | 3 | **INSP-S5** | Inspection station | 0.69 high | Defect uptick correlated with PAINT-B2 | 0–4 h |
> | 4 | **PAINT-B2** | Paint booth | 0.62 medium | Inlet temperature drift | 8–24 h |
> | 5 | **CNC-M07** | CNC mill | 0.55 medium | Tool wear acoustic signature | 24–72 h |
>
> **Recommended tonight:**
> - Approve WO-77821 (WELD-A12 bearing) for the 06-07 22:00 changeover.
> - Approve WO-77815 (CONV-C3 lube + ramp) for the 18:00 break.
> - Adjust PAINT-B2 setpoint now — no downtime needed.
>
> [ Approve all 3 WOs ]  [ Drill into CONV-C3 ]

---

## Q2. Why is Line 3 running below target throughput?

**Tools called:**
1. `query_twins({ line: "BIW-L3" })` → returns WELD-A12, CONV-C3, plus 6 others.
2. `get_telemetry({ assetId: "CONV-C3", window: "P1D", metrics: ["motor_current_a","speed_m_min"] })`
3. `vector_search({ query: "conveyor overcurrent trip start current trend", k: 5, assetType: "conveyor" })`

**Answer:**

> Line 3 (BIW-L3) is at **92.1% of target** for this shift. The drag is dominated by **CONV-C3**, which tripped at 14:21:55 on error `E-OL-201` (motor overcurrent) and has been stopped for ~3 minutes. Telemetry shows starting current has been climbing 1.6× baseline over the last 3 days — a known precursor to this trip (see `KB-MAN-DAIFUKU-PR3-p18` and the closed incident `INC-2024-08-19-C3`, which had an identical pattern and was resolved by chain lubrication + lower acceleration ramp).
>
> Secondary drag: **WELD-A12** is still running but at slightly reduced cycle time as the axis-2 vibration approaches its bearing-wear threshold (0.78 risk).
>
> **Recommended actions:**
> 1. Approve **WO-77815** for CONV-C3 at the 18:00 break (25 min downtime, recovers ~70 vehicles/shift).
> 2. Approve **WO-77821** for WELD-A12 at the next changeover (06-07 22:00).
>
> [ Approve WO-77815 ]  [ Approve WO-77821 ]  [ Show CONV-C3 telemetry ]

---

## Q3. Show me similar past incidents for WELD-A12.

**Tools called:**
1. `vector_search` over `events.embedding` filtered by `assetType: "welding_robot"`, query = "axis-2 vibration trending toward bearing wear threshold".

**Answer:**

> Top matches from historical incidents:
>
> | Incident | Asset | Date | Pattern | Resolution | MTTR |
> |---|---|---|---|---|---|
> | **INC-2025-03-14-A07** | WELD-A07 | 2025-03-14 | Vibration climb 3.2→5.4 mm/s over 9 days | Bearing kit replacement | 47 min |
> | INC-2024-10-02-A14 | WELD-A14 | 2024-10-02 | Vibration climb over 6 days | Bearing replacement + re-master | 52 min |
> | INC-2024-05-22-A03 | WELD-A03 | 2024-05-22 | Sharp jump after slow drift | Bearing replacement | 61 min |
>
> Field note from `tech.diaz` (2026-04-11) is also relevant: *"If we replace the bearing within the slow-climb window we always avoid the trip."*
>
> All three historical cases used part **FANUC-BRG-A2-9921**. WELD-A12 currently matches the early phase of this pattern.

---

## Q4. What maintenance action should we take now to avoid downtime on WELD-A12?

**Tools called:**
1. `query_twins({ id: "WELD-A12" })`
2. `vector_search({ query: "axis 2 bearing wear vibration replacement procedure", assetType: "welding_robot" })`

**Answer:**

> **WELD-A12** is at risk score **0.78 (high)**. Axis-2 vibration has risen from 3.1 to 4.8 mm/s over 6 days — slope 0.041 mm/s per shift. The FANUC R-2000iC manual **§7.4.2** specifies replacing the axis-2 bearing kit (P/N **FANUC-BRG-A2-9921**) when vibration sustains above 5.0 mm/s. A similar pattern on **WELD-A07** (`INC-2025-03-14-A07`) was resolved by bearing replacement in 47 minutes.
>
> **Recommended:** schedule bearing replacement at the next planned changeover **2026-06-07 22:00** (≈45 min downtime, technician Diaz). Part is in stock at Bay 4 — I can pre-stage it via AGV-12.
>
> [ Open Work Order ]  [ Show telemetry ]  [ View manual §7.4.2 ]  [ See INC-2025-03-14-A07 ]

---

## Q5. Which vehicle batches may be impacted by the PaintBooth-2 anomaly?

**Tools called:**
1. `query_twins({ id: "PAINT-B2" })` → impacted batches list.
2. `query` on `production` collection for overlap window with the drift.
3. `vector_search({ query: "paint booth temperature drift orange peel defect inspection procedure", source: "sop" })`

**Answer:**

> The inlet temperature on **PAINT-B2** has been **3.8°C below setpoint** for 12 hours. During this window the booth painted batch **BATCH-EV5-20260605-S2** (last 40 VINs, range **1NS4EV5A0RP012480–1NS4EV5A0RP012519**) plus the final 22 VINs of BATCH-EV5-20260605-S1.
>
> Per **SOP-PAINT-09**, all 62 vehicles should be routed to the orange-peel inspection protocol on Line FA-L1. Historical precedent: **INC-2025-11-02-B2** had a 4.2°C drift and required rework on 38 vehicles — the inspection protocol caught all of them before shipment.
>
> **Recommended actions:**
> 1. Adjust PAINT-B2 setpoint compensation by +3.8°C now (no downtime).
> 2. Flag the 62 VINs to the inspection queue at INSP-S5.
> 3. Open a damper inspection WO for PAINT-B2 within 24h.
>
> [ Apply all 3 ]  [ Show VIN list ]  [ Open SOP-PAINT-09 ]

---

## Q6. Summarize last night's shift for the BIW area.

**Tools called:**
1. `events` aggregate filtered by `line: "BIW-L*"` and `ts: { $gte: lastNightStart, $lt: lastNightEnd }`.
2. `query_twins({ line: { $regex: "^BIW-" } })` for risk drift.

**Answer:**

> **BIW area, S3 shift (22:00–06:00):**
> - Output: 198 / 210 planned units (94.3%).
> - Open events: 4 (1 high, 2 medium, 1 low).
> - **High:** WELD-A12 axis-2 vibration crossed 4.6 mm/s for the first time (`EVT-2026-06-05-00172`).
> - **Medium:** CONV-C3 start current 1.45× baseline on 6 starts (`EVT-2026-06-05-00161`).
> - **Medium:** WELD-A09 weld-quality index dipped to 0.951 for 18 minutes — recovered on its own.
> - **Low:** AGV-12 missed-pickup at 03:42, auto-recovered.
> - No unplanned downtime.
>
> Carry-forward: WELD-A12 risk is now 0.78 (was 0.66 at shift start). Recommend opening a PM WO today.

---

## Q7. What's our predicted unplanned downtime cost this week?

**Tools called:**
1. `query_twins({ riskGte: 0.5 })` aggregating predicted downtime hours × cost-per-hour map.

**Answer:**

> Predicted unplanned downtime cost this week, **if no proactive action is taken:**
>
> | Line | Hours | Cost (USD) |
> |---|---|---|
> | BIW-L3 | 6.2 | $930k |
> | PAINT-L1 | 4.4 | $660k |
> | MACH-L2 | 1.8 | $180k |
> | FA-L1 | 1.0 | $90k |
> | LOGISTICS | 1.1 | $40k |
> | **Total** | **14.5 h** | **~$1.9M** |
>
> Approving the 6 pending recommended actions (3 WOs, 2 setpoint adjustments, 1 battery swap) reduces this to **~$110k** of residual risk — a net **$1.8M avoided this week.**
>
> [ Approve all 6 ]  [ Review one by one ]

---

## Q8. (Adversarial) Should we just ignore the vibration trend on WELD-A12 until the next scheduled PM?

**Answer:**

> I would advise against waiting for the calendar-based PM (due **2026-07-12**). Three reasons:
>
> 1. The current vibration slope (0.041 mm/s per shift) will reach the 5.0 mm/s threshold in 2–4 days, well before the PM date.
> 2. The historical pattern (INC-2025-03-14-A07 and 2 other cases) shows a sharp jump occurs 4 hours before trip once the slow-climb phase ends — the trip is much more disruptive than a planned replacement.
> 3. Estimated cost of waiting: ~$320k of unplanned downtime + bearing damage to adjacent components. Estimated cost of acting at the 06-07 changeover: 45 min of planned downtime during a window that's already scheduled (no incremental cost).
>
> If you still want to defer, I can set a stricter threshold (4.6 mm/s) to alert you again before the trip — but I do not recommend deferring.
