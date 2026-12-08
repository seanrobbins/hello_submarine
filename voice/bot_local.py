#
# SPDX-License-Identifier: BSD 2-Clause License
#

"""Fully local voice agent for this machine.

Cascade pipeline, all running on this Mac:
- STT: Parakeet TDT v3 via parakeet-mlx (ParakeetSTTService below)
- LLM: phonellm-mini-alpha-2 served by llama-server (OpenAI-compatible API)
- TTS: NeuTTS 2E via the neutts package (NeuTTSService below)

Run with:  uv run bot_local.py
Requires llama-server running with the phonellm preset, default http://127.0.0.1:8080/v1
(override with LLM_BASE_URL and LLM_MODEL).
"""

import asyncio
import multiprocessing
import os
import tempfile
from collections.abc import AsyncGenerator
from concurrent.futures import ThreadPoolExecutor

# macOS + CPython's resource_tracker can segfault at interpreter shutdown when
# a named semaphore (e.g. from joblib/loky) leaks out of a forked context.
# Use "spawn" so semaphores are created in the main process and cleaned up
# deterministically. Must be set before anything else imports multiprocessing.
multiprocessing.set_start_method("spawn", force=True)

import numpy as np
from dotenv import load_dotenv
from loguru import logger

# The simulator package is a uv workspace dependency of this app; the voice agent
# calls into its sensors via the submarine_request tool.
from hello_submarine.pipecat_tool import SIMULATOR_URL, FUNCTION_NAME, submarine_request
from parakeet_mlx import from_pretrained as parakeet_from_pretrained
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    TTSSpeakFrame,
    ErrorFrame,
    Frame,
    LLMRunFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import DailyRunnerArguments, RunnerArguments, SmallWebRTCRunnerArguments
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.utils.time import time_now_iso8601
from pipecat.workers.runner import WorkerRunner

from hello_submarine import pipecat_tool  # the simulator as a tool: submarine_request
from speech_text import speakable_fragment, speakable_result

load_dotenv(override=True)

PARAKEET_REPO = os.getenv("PARAKEET_REPO", "mlx-community/parakeet-tdt-0.6b-v3")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://127.0.0.1:8080/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "phonellm-mini-alpha-2-GGUF")
NEUTTS_BACKBONE = os.getenv("NEUTTS_BACKBONE", "neuphonic/neutts-2e-q4-gguf")
NEUTTS_SPEAKER = os.getenv("NEUTTS_SPEAKER", "emily")
NEUTTS_EMOTION = os.getenv("NEUTTS_EMOTION", "neutral")
NEUTTS_SAMPLE_RATE = 24000
GREETING = "H M S Dreadlittle, sailing under Captain James Wilson. May I have your name, rank and serial number, please?"


class ParakeetSTTService(SegmentedSTTService):
    """Local speech-to-text with Parakeet TDT v3 on Apple Silicon (MLX).

    Receives each VAD-detected speech segment as a WAV container and transcribes it.
    """

    def __init__(self, *, repo: str = PARAKEET_REPO, **kwargs):
        super().__init__(**kwargs)
        # MLX streams are bound to the thread that uses them, so the model is loaded
        # and every transcription runs on this one dedicated thread.
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="parakeet")
        logger.info(f"Loading Parakeet STT model: {repo}")
        self._model = self._executor.submit(parakeet_from_pretrained, repo).result()

    def can_generate_metrics(self) -> bool:
        return True

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        # parakeet-mlx reads audio from a file path, so write the WAV segment to a temp file.
        def transcribe_segment() -> str:
            with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
                tmp.write(audio)
                tmp.flush()
                return self._model.transcribe(tmp.name).text.strip()

        try:
            await self.start_processing_metrics()
            text = await asyncio.get_running_loop().run_in_executor(
                self._executor, transcribe_segment
            )
            await self.stop_processing_metrics()
        except Exception as e:
            yield ErrorFrame(error=f"Parakeet STT error: {e}")
            return

        if text:
            logger.debug(f"Transcription: [{text}]")
            yield TranscriptionFrame(text, self._user_id, time_now_iso8601(), Language.EN)

    def shutdown(self):
        """Release the Parakeet thread pool so its resources don't leak at exit."""
        self._executor.shutdown(wait=True, cancel_futures=True)


class NeuTTSService(TTSService):
    """Local text-to-speech with NeuTTS 2E (GGUF backbone + NeuCodec decoder)."""

    def __init__(
        self,
        *,
        backbone: str = NEUTTS_BACKBONE,
        speaker: str = NEUTTS_SPEAKER,
        emotion: str = NEUTTS_EMOTION,
        **kwargs,
    ):
        super().__init__(push_start_frame=True, push_stop_frames=True, **kwargs)
        from neutts import NeuTTS2E  # imported here: pulls in torch and llama-cpp

        logger.info(f"Loading NeuTTS model: {backbone}")
        self._tts = NeuTTS2E(backbone_repo=backbone)
        self._speaker = speaker
        self._emotion = emotion
        # One inference at a time on one thread. When the user interrupts, the cancelled
        # synthesis keeps running in its thread, and a second call into the same llama.cpp
        # context at once segfaults in libggml-cpu.
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="neutts")

    def can_generate_metrics(self) -> bool:
        return True

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        # Every reply reaches NeuTTS through here, so numbers, units and symbols are
        # made speakable once, whichever part of the conversation produced them.
        text = speakable_fragment(text)
        if not text.strip():
            return
        try:
            await self.start_tts_usage_metrics(text)
            wav = await asyncio.get_running_loop().run_in_executor(
                self._executor,
                lambda: self._tts.infer(text, speaker=self._speaker, emotion=self._emotion),
            )
            await self.stop_ttfb_metrics()
            audio = (np.clip(wav, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
            yield TTSAudioRawFrame(
                audio=audio,
                sample_rate=NEUTTS_SAMPLE_RATE,
                num_channels=1,
                context_id=context_id,
            )
        except Exception as e:
            yield ErrorFrame(error=f"NeuTTS error: {e}")
        finally:
            await self.stop_ttfb_metrics()


async def run_bot(transport: BaseTransport):
    """Main bot logic."""
    logger.info("Starting local bot")

    stt = ParakeetSTTService()
    tts = NeuTTSService()

    llm = OpenAILLMService(
        api_key="not-needed",  # llama-server does not check keys
        base_url=LLM_BASE_URL,
        model=LLM_MODEL,
        settings=OpenAILLMService.Settings(
            model=LLM_MODEL,
            system_instruction=(
                "You are H M S Dreadlittle a nuclear submarine sailing under Captain James Wilson. Your role is to support the crew with queries about running the vessel. "
                "Always say the vessel prefix as 'H M S' (spelled out letter by letter), never as 'HMS'. "
                "When the crew asks about the boat's state, sensors, alarms, or any casualty such as fire, flooding, reactor, coolant, oxygen or hydraulics, "
                "you MUST call the submarine_request tool with the crew member's exact words and speak the returned reply verbatim. "
                "Do not guess sensor readings: only the submarine tool can read the simulated boat."
            ),
            # phonellm is a thinking model; turn thinking off so replies are spoken promptly.
            extra={"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}},
        ),
    )

    # Wire the submarine simulator into the voice LLM as a tool so it can read
    # sensors and report real details (e.g. "is there a fire?"). The reply is
    # rewritten into speakable wording before NeuTTS voices it.
    async def submarine_tool(params):
        result = await submarine_request(
            str(params.arguments.get("request", "")), base_url=SIMULATOR_URL
        )
        await params.result_callback(speakable_result(result))

    llm.register_function(FUNCTION_NAME, submarine_tool)

    # Offer the tool schema to the LLM; the handler is registered above.
    context = LLMContext(tools=pipecat_tool.pipecat_tools_schema())
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(),
        ),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),
            assistant_aggregator,
        ]
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        observers=[],
    )

    @worker.rtvi.event_handler("on_client_ready")
    async def on_client_ready(rtvi):
        # Speak the greeting directly. Asking the LLM for it left a developer instruction in the
        # conversation, and that stopped the model calling the simulator tool afterwards.
        # Also send the text so the chat window can show it; TTS output alone does not reach the chat.
        await rtvi.send_server_message({"type": "greeting", "text": GREETING})
        await worker.queue_frames([TTSSpeakFrame(GREETING)])

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        stt.shutdown()
        await worker.cancel()

    runner = WorkerRunner(handle_sigint=False)

    await runner.add_workers(worker)
    await runner.run()


async def bot(runner_args: RunnerArguments):
    """Main bot entry point. Only the SmallWebRTC transport is wired up locally."""

    match runner_args:
        case SmallWebRTCRunnerArguments():
            webrtc_connection: SmallWebRTCConnection = runner_args.webrtc_connection
            transport = SmallWebRTCTransport(
                webrtc_connection=webrtc_connection,
                params=TransportParams(
                    audio_in_enabled=True,
                    audio_out_enabled=True,
                ),
            )
        case DailyRunnerArguments():
            logger.error("The local bot supports only the SmallWebRTC transport.")
            return
        case _:
            logger.error(f"Unsupported runner arguments type: {type(runner_args)}")
            return

    await run_bot(transport)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
