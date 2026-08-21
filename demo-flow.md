# Demo Flow — Speaker Script (12 minutes)

This is the click-by-click script for delivering the Leafy Motors Smart Factory Digital Twin demo. Read the **say** lines aloud, do the **do** lines in the UI. Keep the chatbot side panel open the whole time so you can pivot if a question lands well.

---

## Pre-flight (do this before the customer joins)

- [ ] Atlas cluster up; sample data loaded (see `samples/`).
- [ ] At least 5 minutes of synthetic telemetry already streamed so trend charts look real.
- [ ] `voyage-4-large` embeddings already generated for `knowledge` and `events` collections.
- [ ] Bedrock model access confirmed for `global.anthropic.claude-sonnet-4-5-20250929-v1:0`.
- [ ] Browser zoomed to 110%, dark mode on, side panel closed except chatbot.
- [ ] Phone on silent. Slack notifications muted.

---

## Scene 1 — Frame the problem (0:00–1:00)

**Say:**
> "Most automotive plants today are reactive. They see a problem after a stoppage, a defect batch, or a manager walks the floor and notices a line is slow. The industry average for unplanned downtime is around 800 hours per plant per year — that's 30–80 million dollars depending on the line.
>
> What we're going to show you in the next 12 minutes is the Leafy Digital Twin — a smart factory built **purely on MongoDB Atlas**, with Voyage AI for embeddings and Amazon Bedrock Claude Sonnet 4.5 for the chatbot. It flips the model from reactive to predictive and proactive — meaning the system not only sees the failure coming, it schedules the fix before it happens. The plant we're using is fictional — Leafy Motors, an EV plant with two lines and 380 connected assets."

**Do:**
- Open the landing page (Plant Heat Map).

---

## Scene 2 — Heat map and the twin concept (1:00–2:30)

**Say:**
> "This is the heat map of the plant. Every dot is a physical asset — welding robot, paint booth, conveyor, CNC, AGV, inspection station. Color is the predicted risk score, updated every minute. Green is healthy, amber is watching, red is action-needed. You can already see — Line 3 has a red conveyor that just tripped, an amber welding robot, and Paint Booth 2 is yellow with a drift."

**Do:**
- Hover over CONV-C3 (red) — tooltip shows risk 0.91, "tripped on overcurrent".
- Hover over WELD-A12 (amber) — tooltip shows risk 0.78, "axis-2 vibration drift".
- Click WELD-A12 to open the twin detail page.

**Say:**
> "Here's the digital twin for one welding robot. In our architecture, a twin is just a MongoDB document — asset identity, current state, last hour of telemetry, predicted risk, recommended action, the production batch it's currently welding, and links to its maintenance history. Because it's a document, it's trivially queryable, trivially extensible, and trivially exposable to apps and to the chatbot."

---

## Scene 3 — Predictive insight (2:30–4:00)

**Do:**
- Scroll to the Predicted Risk panel. Show the 7-day vibration sparkline climbing.

**Say:**
> "Axis-2 vibration on this robot has climbed from 3.1 to 4.8 mm/s over six days. That's a slope of about 0.04 millimeters per second per shift. Our model — a small SageMaker endpoint behind a Lambda — scored this twin two minutes ago at 0.78 risk and predicts the bearing wear threshold will be crossed in 48 to 96 hours.
>
> Important framing: this is the **predictive** part. The model tells us *what* and *when*. The proactive part comes next."

---

## Scene 4 — Vector search surfaces tribal knowledge (4:00–5:30)

**Do:**
- Scroll to the "Similar past incidents" panel.

**Say:**
> "This panel is powered by MongoDB Atlas Vector Search. We embedded every closed incident report with Voyage AI's `voyage-4-large` model — 1024 dimensions, cosine similarity. When the twin's state changed, the system embedded a short summary of the current condition and ran a k-nearest-neighbor search across thousands of historical incidents.
>
> Top match: **INC-2025-03-14-A07** — a sibling robot that had the exact same vibration pattern fifteen months ago. Resolved by replacing the axis-2 bearing kit in 47 minutes."

**Do:**
- Scroll to "Relevant manual sections" panel.

**Say:**
> "Same idea, different corpus. We embedded the FANUC maintenance manual, all the standard operating procedures, and even technician field notes. The top match is **section 7.4.2** of the FANUC manual — and there's a tagged note from `tech.diaz` saying *'if we replace the bearing within the slow-climb window we always avoid the trip.'*
>
> Tribal knowledge becomes searchable."

---

## Scene 5 — Chatbot, predictive query (5:30–7:30)

**Do:**
- Open the chatbot panel.
- Type: **"Which assets are most likely to fail in the next 7 days?"**

**Say:**
> "The chatbot is a FastAPI orchestrator. It calls Amazon Bedrock — Claude Sonnet 4.5 via the global cross-region inference profile — with a tool-use schema. Claude decides which tools to call: a structured Mongo query for risk-ranked twins, a time-series aggregation if it needs trends, vector search for past incidents or manuals.
>
> Notice it didn't need vector search for this one — pure structured query. And the answer cites every asset ID."

**Do:**
- Read the ranked table answer aloud.

---

## Scene 6 — Chatbot, proactive query (7:30–9:00)

**Do:**
- Type: **"What should we do now to avoid downtime on WELD-A12?"**

**Say:**
> "Now it has to combine three things: the twin's current state, the past incident pattern, and the manual procedure. Watch the tool calls — `query_twins`, `vector_search` on incidents, `vector_search` on manuals — and Bedrock synthesizes the answer."

**Do:**
- Read the answer. Highlight the **citations** — INC-2025-03-14-A07, manual §7.4.2 — and the **action buttons**.

**Say:**
> "Every recommendation is grounded. We don't allow ungrounded recommendations on a factory floor. If a customer asks us 'can your chatbot hallucinate', the answer is: it can be wrong about which tool to call, but it cannot invent a part number or a manual section, because every answer is built from retrieved evidence and every claim links back to the source document."

---

## Scene 7 — Closing the loop (9:00–10:30)

**Do:**
- Click "Open Work Order" on the chatbot answer.
- Confirm the work order modal.

**Say:**
> "One click. The work order is now in our CMMS — in a real deployment that's Maximo or SAP PM. It's scheduled for the next planned changeover at 22:00 on June 7, so there's zero unplanned downtime. The system has already pre-staged the bearing kit via AGV-12 to the right station, notified technician Diaz on Teams, and added the work order to the twin's metadata.
>
> That's the **proactive** part. Predicting the failure earned us a dashboard. Scheduling the fix during planned downtime earns us the dollar savings."

**Do:**
- Briefly show the twin's `maintenance.openWorkOrders` array now contains the new WO.

---

## Scene 8 — Quality trace, cross-asset reasoning (10:30–11:30)

**Do:**
- Navigate to the Quality Trace screen.
- Click on the "orange-peel" defect type.

**Say:**
> "Final example — quality. The inspection station INSP-S5 has detected a 1.4 percentage-point uptick in orange-peel defects on the left-rear quarter over the last 3 days. By itself that's a quality problem.
>
> The twin relationship graph traces it upstream: every defective vehicle passed through Paint Booth 2 during a window where the inlet temperature was 3.8 degrees below setpoint. The chatbot has already drafted a setpoint correction and a 40-VIN re-inspection list."

**Do:**
- Show the auto-generated VIN list and the recommended setpoint adjustment.

**Say:**
> "This kind of upstream causal trace — connecting a quality outcome at the end of the line to a process drift in the middle of the line — is almost impossible to do manually. It works because every relevant entity is a document in the same database, joinable on asset ID, batch ID, and time."

---

## Scene 9 — Executive view (11:30–12:00)

**Do:**
- Switch to the Executive Dashboard.

**Say:**
> "Last screen — the executive view. The headline number is **predicted unplanned downtime cost this week**, broken down by line. Right now the model is forecasting 14.5 hours and about 1.9 million dollars of exposure. If we approve all six pending proactive recommendations — three work orders, two setpoint adjustments, one battery swap — that drops to about 110 thousand dollars of residual risk. **1.8 million dollars avoided in one week, on one plant.**
>
> That's the business case. Predictive insight is interesting. Proactive workflows tied to your existing CMMS, your existing MES, and your existing teams — that's where the dollars are."

---

## Common audience questions (have answers ready)

| Q | Short answer |
|---|---|
| "How do we onboard a new asset type?" | Add a new schema fragment to `twins.type`, add the IoT topic mapping in the writer Lambda, define a vector pre-filter. ~2 days of work. |
| "What if Bedrock is down?" | Structured dashboards continue to work without the LLM. Chatbot has cached recent answers and canned fallbacks per intent. |
| "Data residency?" | Atlas in-region (your choice of AWS region), Bedrock in-region, IoT Core in-region. Raw telemetry never leaves the region. |
| "Why MongoDB instead of Postgres + Pinecone + Influx?" | One database for documents, time-series, and vectors. Fewer integrations, lower ops cost, faster to ship. The price you pay vs. specialized engines is small at this scale and lined up against the architectural simplicity it wins. |
| "Why Voyage instead of Titan or Cohere?" | `voyage-4-large` is consistently top-tier on MTEB retrieval, and the embedding cost is low enough that we don't sweat it. Trivial to swap — we keep the embedding call behind an interface. |
| "Does the chatbot do write actions autonomously?" | No. Every write action (work order, setpoint, reroute) requires user confirmation. All tool calls are logged to a `chat_audit` collection for compliance. |
| "How do you retrain models?" | Raw telemetry lives in S3 (Parquet) for as long as you want. SageMaker pipelines retrain on schedule; new model version writes its version string into the twin's `predictedRisk.modelVersion` for traceability. |
| "Multi-plant?" | The same schema scales to many plants — add a `plantId` field on every document, partition by plant for compliance, shard if you exceed a single cluster's capacity. |
| "Edge / offline?" | AWS IoT Greengrass at the edge can run a stripped-down version of the risk scorer offline for critical-loop assets. The twin syncs when connectivity returns. |
| "What about cyber?" | OT segregation, X.509 device certs, Atlas private endpoints, Bedrock Guardrails, Cognito role-based access, audit logs on every tool call. |

---

## What to do if the demo breaks

- **Atlas slow / unresponsive:** Switch to the static screenshot deck (linked from the speaker notes). Continue narrating; nobody will notice.
- **Bedrock timeout:** Use the cached answers in `samples/chat_transcripts.md` — paste them verbatim and explain you're "showing a recent session" to keep momentum.
- **Telemetry stream stopped:** The twin pages still render from the last `currentState`. Just don't draw attention to the sparklines.
- **You forget a number:** "Order of magnitude" works fine — "low single-digit millions per week", "tens of thousands per asset per year". Don't make up specific figures.

---

## Closing line (always end with this)

> "What we just walked through is built on technology our customers already have or can adopt in days: MongoDB Atlas, AWS, a couple of embedding and LLM calls. The hard part is not the stack — it's identifying the two or three high-value use cases per plant and wiring them all the way through to a work order. We'd like to do that exercise with your team on one line. Two weeks to design it, six weeks to MVP, twelve weeks to a real proactive workflow saving real dollars. Where would you like to start?"
