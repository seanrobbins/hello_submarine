"""Settings from the environment (and a local .env file, which is never committed)."""
from __future__ import annotations

import os
from dataclasses import dataclass

try:
    from dotenv import load_dotenv
except ImportError:  # optional
    load_dotenv = None


@dataclass(frozen=True)
class Settings:
    base_url: str
    model: str
    api_key: str | None
    llm_mode: str  # "auto" (LLM with scripted fallback on error) or "fallback" (scripted only)
    llm_timeout_s: float
    sim_speed: float  # simulated seconds per real second while the boat idles
    wait_speed: float  # simulated seconds per real second during wait_and_observe
    hold_timeout_s: float = 60.0  # real seconds before an unconfirmed held order lapses
    pipecat_url: str = "http://127.0.0.1:7860"  # Pipecat voice instance the chat connects to

    @property
    def llm_enabled(self) -> bool:
        return self.llm_mode != "fallback" and bool(self.api_key)


def load_settings() -> Settings:
    if load_dotenv:
        load_dotenv()
    return Settings(
        base_url=os.getenv("LOCAI_BASE_URL", "https://capgemini.locai.computer/v1"),
        model=os.getenv("LOCAI_MODEL", "locaione/Locai-N-3.5-59GB"),
        api_key=os.getenv("LOCAI_API_KEY") or None,
        llm_mode=os.getenv("LLM_MODE", "auto").lower(),
        llm_timeout_s=float(os.getenv("LLM_TIMEOUT_S", "60")),
        sim_speed=float(os.getenv("SIM_SPEED", "1.0")),
        wait_speed=float(os.getenv("WAIT_SPEED", "3.0")),
        hold_timeout_s=float(os.getenv("HOLD_TIMEOUT_S", "60")),
        pipecat_url=os.getenv("PIPECAT_URL", "http://127.0.0.1:7860"),
    )
