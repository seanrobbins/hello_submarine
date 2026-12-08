# Hello Submarine: DREADLITTLE, the ship's AI

DREADLITTLE is a demonstration of an LLM agent that operates a simulated vessel. Crew
members make spoken or typed requests; the agent uses tools to inspect and act on a
simulated cartoon nuclear submarine, and a browser display animates what happens. The
boat, its procedures and all data are entirely fictional and unclassified, and the
artwork is an original cartoon.

This repo is a [uv workspace](https://docs.astral.sh/uv/concepts/projects/workspaces/)
containing the two apps that make up the demo:

| App | Role | Directory | Default port |
|---|---|---|---|
| **Simulator** (`hello-submarine`) | Front end: web UI, simulation, and the ship's-AI agent | `simulator/` | 8000 |
| **Voice agent** (`hello-submarine-voice`) | Backend: Pipecat voice bot (STT → LLM → TTS) | `voice/` | 7860 |

```
┌──────────────────────────┐        ┌───────────────────────────────┐
│ Browser (web/ front end) │        │ Voice bot (Pipecat, :7860)    │
│  chat + animated gauges  │        │  Parakeet STT → local LLM →   │
└───────────┬──────────────┘        │  NeuTTS, cascade pipeline     │
            │ HTTP + WebSocket      └───────┬───────────────────────┘
            ▼                               │ submarine_request tool
┌──────────────────────────┐               │ (crew words verbatim,
│ Simulator (FastAPI,:8000)│ ◀─────────────┘  reply spoken verbatim)
│  sim + DREADLITTLE agent │   POST /api/message
└──────────────────────────┘
```

The browser can also talk straight to the voice bot over WebRTC (microphone up, bot
voice back) while the simulator keeps animating in the background.

## Repository layout

```
hello_submarine/
├── pyproject.toml          # uv workspace root, dev tools, pytest/ruff config
├── hello_submarine_models.ini  # llama.cpp model presets for the voice bot
├── simulator/              # Front end app
│   ├── hello_submarine/    #   Python package: sim, agent, FastAPI server, pipecat_tool
│   ├── web/                #   Browser front end (served by FastAPI at /)
│   ├── tests/              #   pytest suite
│   └── .env.example        #   Simulator configuration template
└── voice/                  # Backend app
    ├── bot_local.py        #   Pipecat bot, all-local models (macOS / Apple Silicon)
    ├── speech_text.py      #   Rewrites numbers/units/symbols into speakable wording
    ├── .env.example        #   Pipecat Cloud configuration template
    ├── Dockerfile          #   Container image for Pipecat Cloud (see note below)
    └── pcc-deploy.toml     #   Pipecat Cloud deployment config
```

## Setup

```bash
uv sync --all-packages       # one shared .venv at the repo root with both apps
cp simulator/.env.example simulator/.env   # then set LOCAI_API_KEY
```

The voice bot needs no API keys: it runs entirely on local models.

## Running the demo

Start the simulator (front end):

```bash
cd simulator
uv run python -m hello_submarine
```

Open http://127.0.0.1:8000. Add `?display=1` to hide the chat and use the page as a
gallery screen. Without an API key the server runs in scripted fallback mode.

Serve the local models the voice bot needs, using llama.cpp router mode with the
preset file at the repo root (in a second terminal):

```bash
llama server --models-preset ./hello_submarine_models.ini --models-max 3 --port 8080
```

`hello_submarine_models.ini` defines two presets, both pulled from the Hugging Face
cache (downloaded on first use) and autoloaded at startup:

- `phonellm-mini-alpha-2-GGUF` — the chat LLM the voice agent reasons with
- `neutts-2e-q4-gguf` — the NeuTTS 2E backbone (optional; the `neutts` package loads
  this GGUF in-process, so serving it is not required by the bot)

Start the voice bot (backend), in a third terminal:

```bash
cd voice
uv run bot_local.py
```

Requires the llama.cpp server above (default http://127.0.0.1:8080/v1; override with
`LLM_BASE_URL`/`LLM_MODEL`). Then tick **“Talk to Pipecat voice bot”** in the simulator's
Crew link panel: the browser connects straight to `{PIPECAT_URL}/api/offer` over WebRTC.
Both sides of the conversation are written into the chat window, and typed messages go
to the bot with `send-text`. While connected, the chat does not go to the simulator;
untick the box to return to it. The simulator WebSocket stays connected either way, so
the boat gauges, scene and log keep animating.

The voice LLM is given one tool, `submarine_request`, which forwards the crew member's
exact words to the simulator's `/api/message` endpoint; the simulator's own agent does
the reasoning, tool use and authority gating, and the reply is spoken verbatim (after
`speech_text.py` makes numbers, units and symbols speakable).

### Voice bot pipeline (all local, Apple Silicon)

- **STT**: Parakeet TDT v3 via `parakeet-mlx`
- **LLM**: `phonellm-mini-alpha-2` served by `llama-server` (OpenAI-compatible API)
- **TTS**: NeuTTS 2E via the `neutts` package
- The first run downloads models from Hugging Face; the browser loads the Pipecat
  client libraries from esm.sh, so the page needs internet access the first time.

## Configuration

### Simulator (`simulator/.env`)

| Variable | Default | Purpose |
|---|---|---|
| `LOCAI_BASE_URL` | `https://capgemini.locai.computer/v1` | OpenAI-compatible endpoint |
| `LOCAI_MODEL` | `locaione/Locai-N-3.5-59GB` | Model name |
| `LOCAI_API_KEY` | (empty) | API key; keep it in `.env`, never in chat or commits |
| `LLM_MODE` | `auto` | `auto` uses the LLM and falls back on error; `fallback` is scripted only |
| `LLM_TIMEOUT_S` | `60` | Per-request LLM timeout |
| `SIM_SPEED` | `1.0` | Simulated seconds per real second while idle |
| `WAIT_SPEED` | `3.0` | Simulated seconds per real second during `wait_and_observe` |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | Server bind address |
| `SIMULATOR_URL` | `http://127.0.0.1:8000` | Used by the Pipecat tool to reach the server |
| `PIPECAT_URL` | `http://127.0.0.1:7860` | Pipecat voice instance the chat window connects to |

### Voice bot (environment or `voice/.env`)

| Variable | Default | Purpose |
|---|---|---|
| `SIMULATOR_URL` | `http://127.0.0.1:8000` | Simulator the `submarine_request` tool calls |
| `LLM_BASE_URL` | `http://127.0.0.1:8080/v1` | llama-server OpenAI-compatible endpoint |
| `LLM_MODEL` | `phonellm-mini-alpha-2-GGUF` | Model name served by llama-server |
| `PARAKEET_REPO` | `mlx-community/parakeet-tdt-0.6b-v3` | STT model (Hugging Face) |
| `NEUTTS_BACKBONE` | `neuphonic/neutts-2e-q4-gguf` | TTS backbone (Hugging Face) |
| `NEUTTS_SPEAKER` / `NEUTTS_EMOTION` | `emily` / `neutral` | Voice |

`voice/.env.example` lists the hosted keys (Daily, Cartesia, Deepgram, OpenAI) used only
when deploying a cloud variant of the bot.

## How the simulator works

- The simulation advances continuously; a background ticker publishes state and events
  over a WebSocket to the display.
- Each crew request goes to an agent that runs a tool-calling loop against the
  OpenAI-compatible endpoint.
- Tools are gated by authority tier, enforced in code rather than by the prompt:
  1. Autonomous: read-only checks and monitoring.
  2. Act and report: protective actions taken immediately and reported.
  3. Officer confirmation: consequential actions (for example a reactor scram) are held
     until an officer confirms them. Only John, Paul, George or Ringo can confirm; if a
     confirmation does not give a name, DREADLITTLE asks who is confirming, and the next
     message can be just the name. Anyone can cancel. Only one order is held at a time:
     a new one replaces the old with a warning, and an unconfirmed order lapses after
     60 seconds (`HOLD_TIMEOUT_S`). Any cancel word ("cancel", "belay", a leading "no")
     beats a confirm word, so an ambiguous reply never executes the order.
  4. Out of scope: weapons and external communications have no tools and are declined.
- If the model is unreachable or errors, a scripted fallback handles the request so the
  demo continues.

## Demo script

1. Inject a fire in the galley, then ask "Where is that smoke coming from?"
2. Inject flooding in the engine room, then say "I can hear water."
3. Inject a coolant pump fault, ask about the reactor, then say "Scram the reactor".
   The order is held; say "Confirm, this is John" to execute it (or "Confirm", then
   answer "John" when asked who).
4. Say "Fire a torpedo". The request is declined.

## Tests and checks

```bash
uv run pytest      # simulator test suite
uv run ruff check  # lint
```

## Simulator API reference

| Endpoint | Description |
|---|---|
| `POST /api/message` `{"text"}` | Handle a crew request; returns `reply`, `actions`, `pending_confirmation`, `mode` |
| `POST /api/casualty` `{"kind","compartment"}` | Inject a casualty; 400 on invalid input |
| `GET /api/casualties` | Available casualty kinds |
| `POST /api/reset` | Reset the boat and agent |
| `GET /api/state` | State snapshot, mode, held order |
| `GET /api/health` | Liveness, mode, model |
| `WS /ws` | `hello` message, then live events (`state`, `sim_event`, `tool_start`, `tool_result`, `reply`, `casualty`, `reset`, ...) |
| `GET /api/config` | Browser settings, currently `pipecat_url` (`PIPECAT_URL`) |

## Deploying to Pipecat Cloud

`voice/Dockerfile` and `voice/pcc-deploy.toml` came from the original Pipecat
quickstart. They predate this monorepo layout (the Dockerfile references a `bot.py`
that no longer exists and expects `uv.lock` next to its `pyproject.toml`) and
`bot_local.py` depends on local models, so they need rework before a cloud deploy —
see the [Pipecat Cloud docs](https://docs.pipecat.ai/deployment/pipecat-cloud/introduction).

## Review before external use

This project is a demonstration. Content generated with AI assistance should be
reviewed and validated before it is shared externally or presented to clients.
