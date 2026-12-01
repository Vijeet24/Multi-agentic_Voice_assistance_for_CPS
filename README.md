# I-CPS Lab — Multi-Agent CPS Voice Assistant

Industrial Cyber-Physical Systems (CPS) voice/text assistant built around a **CrewAI hierarchical multi-agent crew** in `multi_agent/`.

Execution path:

`user query → /api/query → multi_agent.main.run_query → IndustrialSystemCrew.kickoff(inputs={'user_query': ...}) → final answer → UI (+ browser TTS)`

## Repository layout

| Path | Purpose |
|------|---------|
| `multi_agent/src/multi_agent/crew.py` | `IndustrialSystemCrew` — hierarchical CrewAI crew + offline fallback |
| `multi_agent/src/multi_agent/config/` | `agents.yaml` (manager + 6 specialists), `tasks.yaml` |
| `multi_agent/src/multi_agent/tools/` | Read-only CrewAI tools, each bound to one specialist's data folder |
| `multi_agent/src/multi_agent/offline.py` | Keyword-routed engine used without an LLM |
| `multi_agent/src/multi_agent/realtime_feed.py` | Read-only MQTT subscriber that fills the realtime/historical folders |
| `multi_agent/agents/<agent>/data/` | Each specialist's own knowledge/data |
| `cps_voice_assistant/backend/` | FastAPI API wrapping the crew |
| `cps_voice_assistant/frontend/` | React voice/text operator UI |
| `cps_voice_assistant/tests/` | Agent and API tests (run offline, on a temp copy of the data) |
| `lab_services*.py` | Lab publisher (PLC → MQTT); not part of the assistant |
| `.env.example` | Configuration template (no secrets) |

## The crew

`IndustrialSystemCrew` uses `Process.hierarchical` with a manager agent that delegates to:

| Specialist | Data | Tool(s) |
|---|---|---|
| Connection specialist | `connection_setup.txt`: network topology (PLC S0, switch S1, AP1–AP4, device signal paths) | `search_connection_document` |
| Software operations specialist | `software_doc.txt`: TIA Portal student guide (WS 2 login, Remote Desktop, TIA V18, HMI_DATA DB13, test sequences) | `search_software_document` |
| Maintenance specialist | `maintainance_doc.txt`: how to read Cognex/RFID/CNC status bits | `search_maintenance_document` |
| Real-time status analyst | `agents/realtime/data/*.csv`: newest sample per device group (+ live MQTT if running) | `read_realtime_status` |
| Historical analysis specialist | `agents/historical/data/*.csv`: full history, True/False counts, state changes | `query_historical_data` |
| Visualization specialist | historical CSVs → SVG in `agents/visualization/data/charts/` | `query_historical_data`, `plot_historical_chart` |

Prompts live in `multi_agent/src/multi_agent/config/agents.yaml`. In offline mode, the same prompts are used for the optional rephrasing step.

Status data: one CSV per device group (`ap_status`, `device_status`, `stock_sensors`, `rfid_status`, `mv540_status`, `cognex_status`, `cnc_status`, `robot_status`) plus the wide `system_telemetry_log.csv`, where `source_thread` names the group. `multi_agent/src/multi_agent/datasets.py` merges both sources per group by timestamp (epoch ms → UTC). "Latest" means the newest row from either file.

### Live-updating CSVs

The status CSVs can be written continuously by the lab logger. Every question re-reads them:

- **Shared folders:** realtime, historical and visualization agents all read both `agents/realtime/data` and `agents/historical/data` (duplicates removed), or the single folder set in `STATUS_DATA_DIR`. A logger can write to either folder.
- **Partial or locked files:** a half-written last line is skipped until complete. A file locked by the writer (or Excel) or caught empty mid-rewrite is retried (`CSV_READ_RETRIES`), then the last good copy is used.
- **Incremental parsing:** only appended bytes are parsed after the first read. At most `CSV_MAX_ROWS` rows per file are kept in memory.
- **Freshness:** a sample newer than `STATUS_LIVE_SECONDS` (default 60) is reported as "live". Older ones are "last recorded … (N min ago)" with a stale warning.
- **Charts:** at most 300 points per series, keeping every state change, on a real time axis.
- **Renamed files:** files are found by keyword (`stock_sensor`, `mv540`, `rfid`, …), and Excel-style `TRUE`/`FALSE` is accepted. Don't save the CSVs from Excel: it rounds epoch-ms timestamps to `1.7932E+12`, which loses the sample times.

Charts are drawn by a built-in SVG renderer, with booleans plotted as 1/0, so no code interpreter or Docker is required. They're served at `/api/charts/<name>.svg`.

### Modes

`CREW_MODE` in `.env` selects the engine:

- `auto` (default): CrewAI when `crewai` is installed **and** `OPENAI_API_KEY` is set. Otherwise offline. If a CrewAI run fails, the query is answered offline and the error is logged.
- `crewai`: always CrewAI. Errors are returned to the UI.
- `offline`: keyword routing to one specialist, answered straight from its folder. When a key is set, the specialist's evidence is lightly rephrased by `OPENAI_MODEL_NAME`.

The UI tags each answer **CrewAI** or **Offline** and lists the files it used.

### Conversation

`multi_agent/src/multi_agent/conversation.py` sits in front of the crew so a chat works like a conversation:

- **Memory:** the last 8 turns of each `conversation_id` are kept in memory and lost when the API restarts.
- **Follow-ups:** questions like "what about RFID 2?", "is it online?" or "tell me more" are resolved against the earlier turns. Long document answers are read out in parts.
- **Small talk:** greetings, thanks and "what can you do?" are answered directly.
- **Spoken-style replies:** in offline mode without an API key, specialist evidence is wrapped in natural sentences: a direct yes/no first, friendly times, and a suggested next step. With a key, the LLM is asked to answer conversationally and is given the recent turns.

In the UI, the microphone sends your question automatically when you pause. **Hands-free conversation** reopens the mic after each answer has been read out. Tap the mic while it is speaking to interrupt.

## Prerequisites

- Python **3.10–3.13** for CrewAI. The API and offline mode also run on newer Python.
- Node.js **18+**
- An OpenAI API key for CrewAI mode

## Installation

```bash
cd /path/to/I-CPS-Lab-VA-
cp .env.example .env          # then set OPENAI_API_KEY
pip install -r cps_voice_assistant/requirements.txt
pip install -e multi_agent     # CrewAI crew (or: cd multi_agent && uv sync)
cd cps_voice_assistant/frontend && npm install
```

## Running

Terminal A, API (from the repo root):

```bash
python cps_voice_assistant/run_api.py --reload
```

`run_api.py` sets the import paths and reads `API_HOST`/`API_PORT`. The equivalent manual command is:
`PYTHONPATH=.:multi_agent/src uvicorn cps_voice_assistant.backend.app:app --port 8000`.

Terminal B, UI:

```bash
cd cps_voice_assistant/frontend && npm run dev
```

Open <http://localhost:5173>. Vite proxies `/api/*` to port 8000.

Single origin: run `npm run build`, then start the API. It serves `frontend/dist` at <http://127.0.0.1:8000>.

## API

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/health` | Readiness, active mode, realtime connection |
| `POST` | `/api/query` | `{ "query": "...", "conversation_id": null }` → `{ answer, agent, role, sources, charts, mode, duration_ms }` |
| `GET` | `/api/realtime` | Latest MQTT snapshot |
| `POST` | `/api/ingest` | `{ "topic": "icps/rfid", "payload": {...} }`; requires `X-Ingest-Token` if `INGEST_TOKEN` is set |
| `GET` | `/api/charts/{name}` | Generated SVG chart |

## Example queries

- Trace the RFID → PLC network path
- What software is used on Workstations 1–4?
- Summarize Cognex camera maintenance guidance
- What is the latest RFID / occupancy status?
- Show historical metrics from the dataset
- Plot historical RFID RSSI trends

## Batch / CLI

```bash
run_crew                                     # default batch of questions
python -m multi_agent.main "Latest robot status?"
```

## Tests

```bash
pytest cps_voice_assistant/tests -q
```

Tests force `CREW_MODE=offline`, disable MQTT, and use a temporary copy of `multi_agent/agents/`.

## Safety

Read-only by design: the MQTT feed only subscribes, the tools only read files, and no endpoint writes to a PLC or commands a device.

## Troubleshooting

| Issue | What to check |
|-------|----------------|
| Answers tagged "Offline" | `crewai` installed on Python ≤3.13? `OPENAI_API_KEY` set? See `/api/health` → `mode` |
| Agents degraded | `/api/health` → `detail` lists missing data files |
| Realtime waiting | Lab publisher running, broker reachable at `MQTT_BROKER:MQTT_PORT` |
| Mic denied / unsupported | Use Chrome/Edge on `localhost` or HTTPS; text input always works |
| Slow answers | CrewAI mode makes several LLM calls per question; this is expected |
