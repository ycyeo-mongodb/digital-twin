"""Generate ~50 pages of realistic OEM engineering manuals covering the six
assets in the Leafy Digital Twin demo, then insert them into the
`engineering_manuals` collection and embed via the MongoDB AI Gateway.

Run:
    python generate_manuals.py

Idempotent: rewrites the whole collection on each run.
"""

from __future__ import annotations

import sys
from typing import Any, Dict, List

from dotenv import load_dotenv

load_dotenv()

from db import engineering_manuals, ensure_indexes, get_client
from embeddings import embed, MODEL


# ---------------------------------------------------------------------------
# Manual definitions (title + list of sections; each section = one manual page)
# ---------------------------------------------------------------------------

MANUALS: List[Dict[str, Any]] = [
    # ============================================================
    # FANUC R-2000iC/210L welding robot (WELD-A12)
    # ============================================================
    {
        "manualId": "MAN-FANUC-R2000iC",
        "title": "FANUC R-2000iC/210L Industrial Robot — Operation & Maintenance Manual",
        "oem": "FANUC",
        "revision": "Rev. F, 2024-11",
        "assetTypes": ["welding_robot"],
        "appliesToModels": ["FANUC R-2000iC/210L"],
        "pages": [
            {
                "section": "1",
                "sectionTitle": "Safety & Lockout Procedures",
                "topics": ["safety", "lockout", "PPE", "startup"],
                "text": (
                    "Chapter 1 — Safety and Lockout Procedures. Before performing any maintenance on the R-2000iC/210L, "
                    "engage the E-Stop pendant, isolate the 480 VAC main disconnect, and apply a padlock in accordance "
                    "with LOTO procedure LOTO-FANUC-R2K. Confirm zero energy at test point TP-3 on the controller "
                    "cabinet. PPE required: cut-resistant gloves (ANSI A4 minimum), safety glasses, and closed-toe "
                    "steel-shank footwear. The robot must be placed in T2 teach mode with speed override set below 25% "
                    "before entering the work envelope. NEVER bypass safety interlocks. Two-person rule applies for all "
                    "work within reach of the tool center point (TCP). Verify pressure-relief on the pneumatic weld gun "
                    "supply line (should read < 0.05 bar) before disconnecting the servo gun connector."
                ),
            },
            {
                "section": "2",
                "sectionTitle": "Startup and Homing Sequence",
                "topics": ["startup", "homing", "calibration"],
                "text": (
                    "Chapter 2 — Startup and Homing Sequence. On cold start, apply main power and wait for the servo "
                    "amplifier lamps to transition from amber to green (approximately 45 seconds). Initiate homing via "
                    "Menu > Setup > Home. The robot will sequentially reference axes J1-J6 against their absolute "
                    "position encoders. Expected axis-2 homing torque is 42-58 Nm; readings above 65 Nm indicate "
                    "excess friction, possibly from bearing wear or contamination — reference Chapter 6 for diagnosis. "
                    "After homing completes, the controller writes a snapshot to persistent memory. Any deviation from "
                    "the reference position greater than 0.02 mm requires re-mastering per Section 3.2."
                ),
            },
            {
                "section": "3",
                "sectionTitle": "Axis-2 Vibration Analysis and Thresholds",
                "topics": ["vibration", "axis2", "diagnostics", "predictive"],
                "text": (
                    "Chapter 3 — Axis-2 Vibration Analysis. The R-2000iC embeds a triaxial MEMS accelerometer on the J2 "
                    "gearbox housing. Sample rate: 4 kHz. Reference vibration RMS band for a healthy J2 axis at 100% "
                    "speed: 2.8-3.4 mm/s. Warning threshold: sustained RMS > 4.0 mm/s over any 60-second window during "
                    "auto operation. Alarm threshold: RMS > 4.8 mm/s or a shift-over-shift positive slope exceeding "
                    "0.03 mm/s/shift for five consecutive production shifts. When the slope threshold is crossed, "
                    "schedule a bearing kit swap per Chapter 5 within 96 hours to avoid unplanned downtime. Vibration "
                    "spectra with a dominant frequency between 118 Hz and 142 Hz strongly correlate with axis-2 upper "
                    "bearing outer-race wear."
                ),
            },
            {
                "section": "4",
                "sectionTitle": "Spindle Temperature Management",
                "topics": ["temperature", "cooling", "spindle"],
                "text": (
                    "Chapter 4 — Spindle Temperature Management. The primary drive motor for J2 uses a closed-loop "
                    "water-glycol cooler regulated to 60 ± 2 °C. Steady-state temperatures during body-in-white welding "
                    "cycles should not exceed 64 °C. Above 68 °C the controller injects a 200 ms dwell every fifth "
                    "cycle to reduce duty; above 72 °C the robot faults with code E-TH-121 and requires a 20-minute "
                    "cool-down. Cooler filter FE-9843 has a scheduled replacement every 90 days. A 3 °C temperature "
                    "rise coincident with rising J2 vibration is a classic signature of degrading lubrication in the "
                    "harmonic drive."
                ),
            },
            {
                "section": "5",
                "sectionTitle": "Axis-2 Bearing Kit Specification (FANUC-BRG-A2-9921)",
                "topics": ["bearing", "parts", "part-number"],
                "text": (
                    "Chapter 5 — Axis-2 Bearing Kit Specification. Part number FANUC-BRG-A2-9921 covers the complete "
                    "J2 bearing service kit including upper and lower cross-roller bearings, seal ring, retaining "
                    "hardware, and OEM-specified low-viscosity grease (SKF LGGB 2). The kit is a mandatory replacement "
                    "unit and must not be substituted with individual bearings. Kit unpacked shelf life: 30 days after "
                    "opening the vapor barrier. Storage temperature: 15-25 °C. Central stores maintains a 4-day inbound "
                    "lead time; contact Maintenance Head to expedite. Compatible with all R-2000iC/210 variants "
                    "including F- and L-suffix long-arm models. Do not use kit part -9920 (superseded, contains "
                    "different seal geometry)."
                ),
            },
            {
                "section": "6",
                "sectionTitle": "Bearing Replacement Procedure",
                "topics": ["procedure", "bearing", "replacement", "maintenance"],
                "text": (
                    "Chapter 6 — Bearing Replacement Procedure. Estimated downtime: 45 minutes. Required tools: "
                    "M-8/M-10/M-12 hex sockets, torque wrench (10-120 Nm range), bearing puller SPX-PT-7 (or "
                    "equivalent), and the FANUC-BRG-A2-9921 kit. (1) Place robot in home position, disconnect servo "
                    "pack per Chapter 1. (2) Remove J2 housing cap M12x30 bolts (torque previously 48 Nm). "
                    "(3) Withdraw the upper cross-roller assembly using the puller — do NOT strike with a mallet. "
                    "(4) Inspect the harmonic drive spline for pitting; if pitted, escalate to OEM service. "
                    "(5) Install new bearings following the kit instruction sheet (torque sequence: cross-pattern, "
                    "18 Nm → 42 Nm → 55 Nm). (6) Apply supplied grease at 12 g total, distributed evenly. "
                    "(7) Reassemble, re-master axis-2 per Section 3.2, and run 30 acceptance cycles. Post-service "
                    "vibration RMS should return to 2.8-3.4 mm/s baseline within the first 20 cycles."
                ),
            },
            {
                "section": "7",
                "sectionTitle": "Weld Quality Troubleshooting",
                "topics": ["weld-quality", "diagnostics", "troubleshooting"],
                "text": (
                    "Chapter 7 — Weld Quality Troubleshooting. The R-2000iC reports a weld-quality index (WQI) per "
                    "spot, computed from measured current, voltage, and secondary resistance. Normal WQI range: "
                    "0.965-0.985. A downward drift correlated with rising J2 vibration typically indicates the tool "
                    "center point (TCP) is drifting outside the ±0.15 mm tolerance because bearing runout has "
                    "increased. Root cause path: (1) confirm vibration trend via Chapter 3, (2) perform TCP check "
                    "against the calibration cube, (3) if TCP deviation > 0.15 mm, schedule bearing kit swap. WQI "
                    "below 0.94 for two consecutive VINs requires an immediate stop for containment inspection."
                ),
            },
            {
                "section": "8",
                "sectionTitle": "Preventive Maintenance Schedule",
                "topics": ["PM", "schedule", "maintenance"],
                "text": (
                    "Chapter 8 — Preventive Maintenance Schedule. 30-day: check J2 grease weepage, verify vibration "
                    "baseline. 90-day: replace cooler filter FE-9843, inspect harness bend radii, check TCP against "
                    "cube (±0.1 mm target). 180-day: verify all axis absolute encoder mastering, cycle test all "
                    "safety I/O. 12-month: full bearing kit swap on all axes if vibration slope has trended positive "
                    "for two consecutive quarters, otherwise inspection-only for J2 and axis-6. 24-month: replace "
                    "cooler pump, replace safety-rated E-Stop button assembly, calibrate temperature sensor TS-701. "
                    "Log each PM to CMMS with the technician ID, start time, and post-service vibration reading."
                ),
            },
        ],
    },

    # ============================================================
    # Dürr EcoPaint RP paint booth (PAINT-B2)
    # ============================================================
    {
        "manualId": "MAN-DURR-ECOPAINT-RP",
        "title": "Dürr EcoPaint RP — Booth Operation & Service Manual",
        "oem": "Dürr Systems",
        "revision": "Rev. B, 2025-03",
        "assetTypes": ["paint_booth"],
        "appliesToModels": ["Dürr EcoPaint RP"],
        "pages": [
            {
                "section": "1",
                "sectionTitle": "Booth Operation Overview",
                "topics": ["overview", "climate", "airflow"],
                "text": (
                    "Chapter 1 — Booth Operation Overview. The EcoPaint RP maintains a Class-100 painting environment "
                    "using downdraft airflow at 47800 ± 200 CMH. Inlet plenum temperature setpoint is nominally 23 °C "
                    "for waterborne basecoats. Booth relative humidity is regulated between 60% and 66% by the "
                    "upstream desiccant handler. Any deviation of inlet temperature exceeding 3 °C from setpoint for "
                    "more than 10 minutes causes downstream defect rates to rise measurably within 15 minutes."
                ),
            },
            {
                "section": "2",
                "sectionTitle": "Climate Control and Setpoint Calibration",
                "topics": ["temperature", "setpoint", "calibration", "damper"],
                "text": (
                    "Chapter 2 — Climate Control and Setpoint Calibration. Setpoints are entered on the operator HMI "
                    "under Menu > Booth > Climate. The primary damper actuator (Belimo LMB24-SR-F) responds to a "
                    "0-10 VDC signal from PLC AI-4-02. A drift greater than 3.8 °C between measured inlet and setpoint "
                    "typically indicates: (a) damper actuator sluggishness — see Chapter 3, (b) desiccant handler "
                    "regeneration cycle, or (c) failed inlet temperature RTD. Recalibrate the RTD monthly against a "
                    "traceable reference; expected error is < ±0.2 °C. When adjusting setpoints, wait 8 minutes for "
                    "the booth to re-stabilize before evaluating downstream defect rates."
                ),
            },
            {
                "section": "3",
                "sectionTitle": "Damper Actuator Diagnostics",
                "topics": ["damper", "actuator", "diagnostics"],
                "text": (
                    "Chapter 3 — Damper Actuator Diagnostics. The Belimo LMB24-SR-F actuator has an expected step "
                    "response of 0.9 seconds for a 10% command change. Response times greater than 2.5 seconds "
                    "indicate degraded internal gearing or reduced motor torque, typically caused by dust ingress. "
                    "Inspect the actuator housing seal every 90 days. Field replacement can be performed in-place "
                    "during a planned shift changeover; expected downtime: 25 minutes. If the actuator faults with "
                    "code E-DA-207 (loss of feedback), replace the unit; refurbishment is not supported. Verify "
                    "damper linkage alignment after replacement using the calibration jig JG-DP-11."
                ),
            },
            {
                "section": "4",
                "sectionTitle": "Orange-Peel Defect Root Cause",
                "topics": ["orange-peel", "defects", "root-cause", "quality"],
                "text": (
                    "Chapter 4 — Orange-Peel Defect Root Cause. Orange-peel defects on the left-rear quarter panel "
                    "typically trace to one of three causes: (1) inlet temperature drift causing improper flash-off — "
                    "see Chapter 2, (2) paint viscosity outside the 22.5 ± 1.5 second Zahn cup range, or (3) spray "
                    "gun tip contamination. When a defect trend is detected downstream, cross-correlate booth "
                    "telemetry for the preceding 30 minutes: temperature drift > 3 °C, humidity excursion > 5 pp, or "
                    "airflow drop > 300 CMH is diagnostic. Impacted vehicles should be flagged for wet-sanding rework "
                    "or full re-spray depending on severity."
                ),
            },
            {
                "section": "5",
                "sectionTitle": "Paint Viscosity Management",
                "topics": ["viscosity", "paint", "quality"],
                "text": (
                    "Chapter 5 — Paint Viscosity Management. All waterborne basecoats must be delivered at 22.5 ± 1.5 "
                    "seconds Zahn #2 cup at the paint mix room. Viscosity is temperature-dependent; the mix room is "
                    "kept at 23 ± 1 °C. Lot-to-lot viscosity variation is the single largest historical driver of "
                    "orange-peel incidents on PaintBooth-2 (per plant records). Verify Zahn cup reading with each new "
                    "drum before opening. If reading is outside spec, notify Quality Head before dispatch to booth."
                ),
            },
            {
                "section": "6",
                "sectionTitle": "Filter Bank Replacement",
                "topics": ["filters", "replacement", "maintenance"],
                "text": (
                    "Chapter 6 — Filter Bank Replacement. The three-stage filter bank consists of prefilter (F7), "
                    "bag filter (F9), and final HEPA (H13). Prefilter change interval: 30 days. Bag filter: 90 days. "
                    "HEPA: 12 months or when pressure drop exceeds 250 Pa. Replacement is a two-person 40-minute task; "
                    "PPE includes N95 respirator and disposable coveralls. Log each change to CMMS with the new "
                    "filter serial numbers for traceability during quality audits."
                ),
            },
            {
                "section": "7",
                "sectionTitle": "Emergency Shutdown and Recovery",
                "topics": ["emergency", "shutdown", "recovery"],
                "text": (
                    "Chapter 7 — Emergency Shutdown and Recovery. Emergency shutdown activates via any of six E-Stop "
                    "buttons around the booth perimeter. On activation, the booth vents to atmosphere, the paint "
                    "supply valve V-401 closes, and downstream conveyor stops. Recovery requires: (1) confirming the "
                    "cause has been addressed, (2) resetting E-Stop, (3) purging the paint line with solvent for 2 "
                    "minutes, (4) confirming climate stabilization, (5) resuming production only after 15 minutes of "
                    "stable telemetry. Never restart production immediately after an E-Stop — the first 8-12 vehicles "
                    "will otherwise be at elevated defect risk."
                ),
            },
        ],
    },

    # ============================================================
    # Daifuku PowerRoll PR-3 conveyor (CONV-C3)
    # ============================================================
    {
        "manualId": "MAN-DAIFUKU-PR3",
        "title": "Daifuku PowerRoll PR-3 — Roller Conveyor Maintenance Manual",
        "oem": "Daifuku",
        "revision": "Rev. C, 2024-08",
        "assetTypes": ["conveyor"],
        "appliesToModels": ["Daifuku PowerRoll PR-3"],
        "pages": [
            {
                "section": "1",
                "sectionTitle": "Drive System Overview",
                "topics": ["drive", "motor", "overview"],
                "text": (
                    "Chapter 1 — Drive System Overview. The PR-3 uses a 15 kW three-phase induction motor coupled to "
                    "a helical gearbox (ratio 32:1) driving a chain-and-sprocket transmission to the head roller. "
                    "Rated line speed at 60 Hz: 12 m/min. Baseline steady-state motor current: 22-24 A. Start-inrush "
                    "peak: typically 1.2× rated during acceleration ramps. Belt tension is set to 1180-1240 N via the "
                    "eccentric tail-roller adjustment; over-tensioning is the leading cause of premature bearing wear."
                ),
            },
            {
                "section": "2",
                "sectionTitle": "Motor Current Trends and Overcurrent",
                "topics": ["current", "overcurrent", "diagnostics", "trending"],
                "text": (
                    "Chapter 2 — Motor Current Trends. Baseline start current spikes typically peak at ~30 A for "
                    "0.7 seconds before settling. Sustained start peaks above 1.4× baseline (>34 A) over three "
                    "consecutive production days indicate mechanical resistance increasing. Root causes in decreasing "
                    "order of frequency: (1) dry drive chain, (2) misaligned tail roller, (3) worn head-roller "
                    "bearing, (4) accumulated debris in chain guide. Fault code E-OL-201 signals overload trip and "
                    "requires investigation before restart."
                ),
            },
            {
                "section": "3",
                "sectionTitle": "Fault Code E-OL-201 — Overload Trip",
                "topics": ["fault", "E-OL-201", "trip", "diagnostics"],
                "text": (
                    "Chapter 3 — Fault Code E-OL-201. This overload trip fires when the drive detects sustained "
                    "current above 130% of rated for more than 3 seconds, or peak current above 200% instantaneously. "
                    "Recovery steps: (1) engage LOTO, (2) inspect for jams or foreign objects, (3) manually rotate "
                    "head roller — resistance should not exceed 45 N·m by hand, (4) check chain slack (target: "
                    "3-8 mm midpoint deflection), (5) reset drive fault via HMI, (6) restart under close observation. "
                    "If the trip recurs within 48 hours after clearance, replace the drive contactor MC-101 as a "
                    "precaution."
                ),
            },
            {
                "section": "4",
                "sectionTitle": "Drive Chain Lubrication",
                "topics": ["chain", "lubrication", "maintenance", "procedure"],
                "text": (
                    "Chapter 4 — Drive Chain Lubrication. Chain lubricant: Mobil Chainforce SHC 320 or equivalent "
                    "ISO VG 320 synthetic. Application interval: 14 days under normal load; 7 days under high-humidity "
                    "conditions. Method: brush-apply 40 mL of lubricant along the top edge of the chain while it is "
                    "moving slowly (< 3 m/min), covering all links. Excess lubricant must be wiped from the chain "
                    "guides to prevent debris accumulation. Never spray-apply — overspray can contaminate the "
                    "vehicle finish downstream."
                ),
            },
            {
                "section": "5",
                "sectionTitle": "Acceleration Ramp Tuning",
                "topics": ["acceleration", "ramp", "tuning", "current"],
                "text": (
                    "Chapter 5 — Acceleration Ramp Tuning. The default acceleration ramp is 2.5 seconds from stop to "
                    "12 m/min. When start-current baseline creeps upward (see Chapter 2), a preventive measure is to "
                    "extend the ramp to 3.5 seconds via HMI Menu > Drive > Ramp > Accel. This reduces peak inrush by "
                    "approximately 25% and buys weeks of runway before a full mechanical PM is required. Extending "
                    "the ramp beyond 4.0 seconds is not recommended — it degrades cycle time and does not help "
                    "further with current reduction."
                ),
            },
            {
                "section": "6",
                "sectionTitle": "Bearing Inspection and Replacement",
                "topics": ["bearing", "inspection", "replacement"],
                "text": (
                    "Chapter 6 — Bearing Inspection. Head-roller bearings (Daifuku part DKU-BRG-HR-4802) are grease-"
                    "sealed and rated for 40,000 hours nominal life. Inspect at every 90-day PM by measuring drag "
                    "torque with a torque wrench; healthy: < 6 N·m, replace: > 10 N·m. Replacement takes 2 "
                    "technicians 90 minutes and requires removing the drive-side end cover. If the bearing has failed "
                    "with visible seal damage, also flush the surrounding chain track with solvent and replace the "
                    "adjacent chain guide plate — contamination shortens the new bearing's life."
                ),
            },
            {
                "section": "7",
                "sectionTitle": "Emergency Stop and Safety Systems",
                "topics": ["emergency", "safety", "e-stop"],
                "text": (
                    "Chapter 7 — Emergency Stop. Four E-Stop pull-cords run the length of the conveyor. Any activation "
                    "commands the drive to a Category-1 stop (controlled deceleration, then power-off within 500 ms). "
                    "Reset requires physically inspecting the entire cord run for the actuated segment (marked by a "
                    "red indicator flag) before pushing the reset button at the head end. Never bypass a triggered "
                    "cord; investigate why it was pulled."
                ),
            },
        ],
    },

    # ============================================================
    # DMG MORI NHX 5000 CNC (CNC-M07)
    # ============================================================
    {
        "manualId": "MAN-DMG-NHX5000",
        "title": "DMG MORI NHX 5000 — Horizontal Machining Center Service Manual",
        "oem": "DMG MORI",
        "revision": "Rev. A, 2025-01",
        "assetTypes": ["cnc"],
        "appliesToModels": ["DMG MORI NHX 5000"],
        "pages": [
            {
                "section": "1",
                "sectionTitle": "Machine Overview and Specifications",
                "topics": ["overview", "specifications"],
                "text": (
                    "Chapter 1 — Machine Overview. The NHX 5000 is a 4-axis horizontal machining center with a "
                    "500x500 mm pallet, 22 kW BT40 spindle, and a 60-tool ATC. Nominal spindle speed: 12,000 rpm; "
                    "rapid feed: 60 m/min. Coolant pressure at nozzle: 330 ± 15 kPa. Acoustic emission sensor mounted "
                    "on the spindle nose provides continuous tool-condition monitoring."
                ),
            },
            {
                "section": "2",
                "sectionTitle": "Acoustic Emission and Tool Wear",
                "topics": ["acoustic", "tool-wear", "monitoring", "diagnostics"],
                "text": (
                    "Chapter 2 — Acoustic Emission and Tool Wear. The onboard AE sensor computes a wear index in the "
                    "0-1 range. Fresh tool (T-117 insert): 0.42-0.50. Warning: sustained above 0.60 for 20 consecutive "
                    "parts. Alarm: above 0.70. When the alarm fires, complete the current part cycle, then swap the "
                    "insert at the next break. Do not attempt in-cycle swap — mid-cut aborts on this machine leave "
                    "chatter marks that require rework. False positives are possible in the first 30 minutes after "
                    "cold start on legacy CNCs (pre-2018 controls); ignore alerts during warm-up on those machines "
                    "per plant convention."
                ),
            },
            {
                "section": "3",
                "sectionTitle": "Insert T-117 Replacement",
                "topics": ["insert", "T-117", "replacement", "tools"],
                "text": (
                    "Chapter 3 — Insert T-117 Replacement. DMG-INSERT-T117 is a coated carbide insert for medium-duty "
                    "steel milling. Estimated downtime for replacement: 10 minutes. Procedure: (1) issue M06 to bring "
                    "tool T-117 to the change position, (2) unclamp via HMI Tool > Manual Unclamp, (3) rotate the "
                    "insert 90° to the next fresh cutting edge or replace with a new insert if all four edges are worn, "
                    "(4) torque the clamp screw to 4.5 N·m, (5) log the swap to CMMS with the pocket number and "
                    "cycle count on the removed edge. Reorder from stores when on-hand inventory drops below 5."
                ),
            },
            {
                "section": "4",
                "sectionTitle": "Coolant System Management",
                "topics": ["coolant", "management"],
                "text": (
                    "Chapter 4 — Coolant System. The through-spindle and flood coolant share a common reservoir with "
                    "10:1 dilution concentrate (Blaser Blasomill 10 or equivalent). Concentration verification: weekly "
                    "refractometer check, target 7-9% Brix. Below 5%, add concentrate; above 12%, dilute with "
                    "deionized water. Coolant nozzle pressure at spindle head: 330 ± 15 kPa. A pressure drop below "
                    "290 kPa indicates a clogged filter or a leaking union. Full coolant change: every 90 days or "
                    "when tramp oil visible on surface exceeds 3 mm depth."
                ),
            },
            {
                "section": "5",
                "sectionTitle": "Spindle Load Monitoring",
                "topics": ["spindle", "load", "monitoring"],
                "text": (
                    "Chapter 5 — Spindle Load Monitoring. Continuous rated load: 68-75% of nameplate during normal "
                    "roughing cycles. Sustained load above 85% indicates one of: dull tooling (cross-reference "
                    "Chapter 2), incorrect feed override, or a workpiece hardness anomaly. Peak momentary load up to "
                    "110% is acceptable for < 2 seconds. Above that, the controller reduces feed automatically and "
                    "logs event M-SP-LD to the alarm history."
                ),
            },
            {
                "section": "6",
                "sectionTitle": "ATC (Automatic Tool Changer) Service",
                "topics": ["ATC", "tool-changer", "service"],
                "text": (
                    "Chapter 6 — ATC Service. The 60-position tool magazine uses a servo-driven gripper. Full tool "
                    "change cycle time: 5.8 seconds pocket-to-pocket. If cycle time exceeds 7 seconds, inspect gripper "
                    "wear pads (part DMG-ATC-PAD-11). Lubricate the magazine chain every 30 days using DMG-recommended "
                    "grease. Any collision alarm during ATC requires a full re-homing of the magazine axis before "
                    "resuming production."
                ),
            },
        ],
    },

    # ============================================================
    # Mobile Industries MI-9 AGV (AGV-12)
    # ============================================================
    {
        "manualId": "MAN-MI-MI9",
        "title": "Mobile Industries MI-9 — AGV Fleet Operations Manual",
        "oem": "Mobile Industries",
        "revision": "Rev. B, 2025-05",
        "assetTypes": ["agv"],
        "appliesToModels": ["Mobile Industries MI-9"],
        "pages": [
            {
                "section": "1",
                "sectionTitle": "Fleet Routing and Task Priority",
                "topics": ["routing", "priority", "fleet"],
                "text": (
                    "Chapter 1 — Fleet Routing. Each MI-9 receives dispatch requests via the fleet manager over the "
                    "plant Wi-Fi mesh. Task priority is a numeric field (1 = lowest, 10 = critical). Bearing-kit "
                    "pre-stage deliveries for high-risk twin PMs run at priority 8 by plant convention. Route "
                    "conflicts are resolved by priority first, then by shortest-remaining-time. AGVs can be manually "
                    "commandeered from the fleet HMI for emergency deliveries."
                ),
            },
            {
                "section": "2",
                "sectionTitle": "Battery Management",
                "topics": ["battery", "management"],
                "text": (
                    "Chapter 2 — Battery Management. The MI-9 uses a swappable 48 V 210 Ah lithium-iron-phosphate "
                    "battery (MI9-BATT-A). Nominal cycle life: 3,500 cycles to 80% capacity. Efficiency index is "
                    "computed as (delivered energy) / (charged energy) per cycle. New battery: 0.94-0.96. "
                    "Fade > 0.6%/week over 30 days indicates capacity loss and schedule a swap. Battery temperature "
                    "must remain below 45 °C during charging; the AGV declines rapid-charge if the pack exceeds 40 °C."
                ),
            },
            {
                "section": "3",
                "sectionTitle": "Battery Swap Procedure (SOP-AGV-04)",
                "topics": ["battery-swap", "procedure", "SOP"],
                "text": (
                    "Chapter 3 — Battery Swap Procedure. Reference SOP-AGV-04. Estimated time: 20 minutes for the "
                    "swap itself, plus 3-5 minutes routing the AGV to the swap bay. (1) Direct AGV to swap bay via "
                    "fleet HMI. (2) Confirm AGV is in Maintenance Mode. (3) Release battery latch (two levers, spring-"
                    "loaded). (4) Withdraw depleted battery onto the swap trolley. (5) Insert fresh battery MI9-"
                    "BATT-A; confirm click-lock on both latches. (6) Exit Maintenance Mode, dispatch AGV back to "
                    "duty. Send removed battery to the bench charger for capacity test."
                ),
            },
            {
                "section": "4",
                "sectionTitle": "Navigation Calibration",
                "topics": ["navigation", "calibration", "SLAM"],
                "text": (
                    "Chapter 4 — Navigation Calibration. The MI-9 uses SLAM-based navigation with LiDAR (Sick "
                    "microScan3) and IMU sensor fusion. Recalibrate the map monthly using the fleet manager's "
                    "recalibration wizard: park the AGV at reference tag T-01, initiate wizard, drive at 0.3 m/s "
                    "along all major aisles. Convergence typically completes in under 15 minutes. Localization error "
                    "should remain below 5 cm at all reference tags after calibration."
                ),
            },
            {
                "section": "5",
                "sectionTitle": "Obstacle Detection Zones",
                "topics": ["obstacle", "safety", "detection"],
                "text": (
                    "Chapter 5 — Obstacle Detection Zones. The MI-9 defines three zones: warning (2.0 m), slow "
                    "(1.0 m), stop (0.4 m). Any object entering the stop zone brings the AGV to a controlled halt "
                    "within 300 ms. Zone parameters are speed-dependent — at slower speeds zones shrink to allow "
                    "closer approach in congested areas. Never modify these zones without a safety engineering "
                    "review; unauthorized modification voids the CE-mark self-declaration."
                ),
            },
            {
                "section": "6",
                "sectionTitle": "Charge Station Protocol",
                "topics": ["charging", "station"],
                "text": (
                    "Chapter 6 — Charge Station Protocol. In-line contact charging is available at stations CS-01 "
                    "through CS-04. AGV drives onto the pad, aligns via reference tag, and closes contactors "
                    "automatically. Charging rate: 0.5 C standard, 1.0 C rapid (requires battery temperature below "
                    "40 °C). Rapid mode is limited to 15-minute bursts to protect cell longevity. If a station is "
                    "unavailable, the AGV requests re-routing via the fleet manager."
                ),
            },
        ],
    },

    # ============================================================
    # Cognex In-Sight L38 inspection station (INSP-S5)
    # ============================================================
    {
        "manualId": "MAN-COGNEX-L38",
        "title": "Cognex In-Sight L38 — Vision Inspection System Manual",
        "oem": "Cognex",
        "revision": "Rev. A, 2025-06",
        "assetTypes": ["inspection_station"],
        "appliesToModels": ["Cognex In-Sight L38"],
        "pages": [
            {
                "section": "1",
                "sectionTitle": "Camera Setup and Lens Configuration",
                "topics": ["camera", "setup", "lens"],
                "text": (
                    "Chapter 1 — Camera Setup. The In-Sight L38 pairs a 12 MP monochrome sensor with a fixed C-mount "
                    "16 mm lens (Cognex CVL-BC16). Working distance for panel inspection: 800-900 mm. Depth of field "
                    "at f/5.6: approximately 40 mm. Ensure the lens iris is set per the profile spec (f/5.6 for "
                    "left-rear quarter panel jobs). A locking ring must be tightened to prevent iris drift under "
                    "vibration."
                ),
            },
            {
                "section": "2",
                "sectionTitle": "Lighting Calibration and Glare Compensation",
                "topics": ["lighting", "glare", "calibration"],
                "text": (
                    "Chapter 2 — Lighting and Glare Compensation. Ring-light module Cognex CVL-RL-LED-24 provides "
                    "diffuse illumination. Target measured intensity at the inspection surface: 1180 ± 40 lux. Between "
                    "14:30 and 15:15 in summer months, external sunlight through the north skylight introduces glare "
                    "on the left-rear inspection region. Compensation: enable Job > Filter > PolarizingOverlay from "
                    "14:15-15:30, or extend inspection dwell time by 200 ms during that window."
                ),
            },
            {
                "section": "3",
                "sectionTitle": "Defect Classification Model",
                "topics": ["defects", "classification", "ML"],
                "text": (
                    "Chapter 3 — Defect Classification. The onboard model classifies panel defects into six categories: "
                    "orange-peel, sag, run, fisheye, contamination, and crater. Confidence threshold above 0.85 marks "
                    "a defect as confirmed. Below 0.65 the vehicle is routed for human inspection. Between 0.65 and "
                    "0.85 the inspection performs a second capture with adjusted lighting. Model version updates are "
                    "pushed monthly; keep the changelog in the CMMS."
                ),
            },
            {
                "section": "4",
                "sectionTitle": "Upstream Defect Correlation",
                "topics": ["upstream", "root-cause", "trace"],
                "text": (
                    "Chapter 4 — Upstream Defect Correlation. When defect rate rises by more than 1.5 sigma over a "
                    "4-hour window on the same defect code, the operator should correlate the trend against upstream "
                    "twin telemetry. For orange-peel defects, PaintBooth-2 (asset PAINT-B2) is the primary suspect: "
                    "cross-reference booth inlet temperature and humidity for the 30 minutes preceding each flagged "
                    "vehicle. See Dürr manual Chapter 4 for the corresponding paint booth root-cause tree."
                ),
            },
            {
                "section": "5",
                "sectionTitle": "Threshold Tuning and False Positives",
                "topics": ["thresholds", "tuning", "false-positive"],
                "text": (
                    "Chapter 5 — Threshold Tuning. If false positives on orange-peel exceed 3 per shift, adjust "
                    "the threshold in Job > Rules > OrangePeel > MinBlobArea from 240 px to 280 px in 10 px steps. "
                    "Never tune below 200 px without QA sign-off, and never above 360 px — those values compromise "
                    "detection of legitimate defects. Log every tuning change with the shift lead approval."
                ),
            },
            {
                "section": "6",
                "sectionTitle": "Preventive Maintenance",
                "topics": ["PM", "maintenance", "schedule"],
                "text": (
                    "Chapter 6 — Preventive Maintenance. Weekly: clean the lens with lens tissue and isopropyl "
                    "alcohol; verify calibration target reads within tolerance. Monthly: check ring-light diffuser "
                    "for dust, re-run intensity calibration. Quarterly: full geometric calibration against target "
                    "TAR-CVL-19. Annually: swap the ring-light module if intensity has degraded more than 8% from "
                    "commissioning baseline."
                ),
            },
        ],
    },
]


# ---------------------------------------------------------------------------
# Build one document per (manual, page)
# ---------------------------------------------------------------------------

def build_documents() -> List[Dict[str, Any]]:
    docs: List[Dict[str, Any]] = []
    for manual in MANUALS:
        for page in manual["pages"]:
            _id = f"{manual['manualId']}-CH{page['section']}"
            embed_text = (
                f"{manual['title']} | Chapter {page['section']}: {page['sectionTitle']}\n\n"
                f"{page['text']}"
            )
            docs.append({
                "_id": _id,
                "manualId": manual["manualId"],
                "manualTitle": manual["title"],
                "oem": manual["oem"],
                "revision": manual["revision"],
                "assetTypes": manual["assetTypes"],
                "appliesToModels": manual["appliesToModels"],
                "section": page["section"],
                "sectionTitle": page["sectionTitle"],
                "page": int(page["section"]),
                "topics": page.get("topics", []),
                "text": page["text"],
                "textForEmbedding": embed_text,
                "charCount": len(page["text"]),
            })
    return docs


def main() -> int:
    print("Connecting to MongoDB...")
    try:
        get_client().admin.command("ping")
    except Exception as e:
        print(f"  FAIL: {e}")
        return 1

    print("Ensuring indexes...")
    ensure_indexes()

    docs = build_documents()
    print(f"Built {len(docs)} manual pages across {len(MANUALS)} manuals covering "
          f"{sorted(set(t for m in MANUALS for t in m['assetTypes']))}.")

    # Wipe + insert.
    coll = engineering_manuals()
    coll.delete_many({})
    coll.insert_many(docs)
    print(f"Inserted {coll.count_documents({})} documents into engineering_manuals.")

    # Embed in batches.
    print(f"Embedding {len(docs)} pages via MongoDB AI Gateway ({MODEL})...")
    BATCH = 16
    ids = [d["_id"] for d in docs]
    texts = [d["textForEmbedding"] for d in docs]

    total = 0
    for i in range(0, len(texts), BATCH):
        batch_ids = ids[i : i + BATCH]
        batch_txt = texts[i : i + BATCH]
        vectors = embed(batch_txt, input_type="document")
        for _id, vec in zip(batch_ids, vectors):
            coll.update_one(
                {"_id": _id},
                {"$set": {"embedding": vec, "embeddingModel": MODEL}},
            )
        total += len(batch_ids)
        print(f"  embedded {total}/{len(texts)}")

    print()
    print("Done. Manual pages available via:")
    print("  db.engineering_manuals.find({assetTypes: 'welding_robot'})")
    print("  ...or vector search via the new `search_engineering_manual` agent tool.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
