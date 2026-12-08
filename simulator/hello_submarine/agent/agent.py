"""The ship's AI: an OpenAI-compatible tool loop with a scripted fallback."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from ..knowledge import system_prompt
from .fallback import ScriptedPilot
from .tools import CONFIRMING_OFFICERS, OFFICERS_TEXT, ToolBox

log = logging.getLogger(__name__)

CONFIRM_RE = re.compile(
    r"\b(confirm(ed)?|affirmative|authori[sz]ed?|approved?|make it so|execute|do it|proceed|carry on)\b", re.I
)
# Cancelling beats confirming: an ambiguous message never executes a held order.
CANCEL_WORDS = re.compile(
    r"\b(cancel(led)?|belay|negative|abort|disregard|hold off|countermand|stand down)\b", re.I
)
LEADING_NO = re.compile(r"^\W*(no|nope|do not|don'?t)\b", re.I)  # "no" only counts at the start
NEGATED_CONFIRM = re.compile(
    r"\b(not|don'?t|never)\s+(\w+\s+){0,2}(confirm|execute|proceed|authori[sz]e|approve)\b", re.I
)
OFFICER_RE = re.compile(r"\b(" + "|".join(CONFIRMING_OFFICERS) + r")\b", re.I)
THINK_RE = re.compile(r"<think>.*?</think>", re.S | re.I)

MAX_TOOL_RESULT_CHARS = 6000


def is_cancellation(text: str) -> bool:
    return any(p.search(text) for p in (CANCEL_WORDS, LEADING_NO, NEGATED_CONFIRM))


def is_confirmation(text: str) -> bool:
    return bool(CONFIRM_RE.search(text)) and not is_cancellation(text)


def officer_name(text: str) -> str | None:
    """The confirming officer named in the message, if any. Speakers are taken at their word."""
    m = OFFICER_RE.search(text)
    return m.group(1).capitalize() if m else None


def clean_reply(text: str | None) -> str:
    text = THINK_RE.sub("", text or "")
    text = re.sub(r"[*_#`>]+", "", text)
    text = re.sub(r"^\s*[-•]\s*", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


def _assistant_message(msg: Any) -> dict:
    return {
        "role": "assistant",
        "content": msg.content or "",
        "tool_calls": [
            {
                "id": tc.id,
                "type": "function",
                "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"},
            }
            for tc in msg.tool_calls
        ],
    }


class SubmarineAgent:
    def __init__(
        self,
        toolbox: ToolBox,
        client: Any | None = None,
        model: str = "",
        max_rounds: int = 8,
        history_turns: int = 6,
        timeout_s: float = 60.0,
    ):
        self.toolbox = toolbox
        self.client = client
        self.model = model
        self.max_rounds = max_rounds
        self.history_turns = history_turns
        self.timeout_s = timeout_s
        self.pilot = ScriptedPilot(toolbox)
        self.history: list[dict] = []
        self.awaiting_officer = False  # we asked who is confirming; the next message may be just a name
        self._lock = asyncio.Lock()

    @property
    def mode(self) -> str:
        return "llm" if self.client is not None else "fallback"

    def reset(self) -> None:
        self.history.clear()
        self.awaiting_officer = False

    async def handle(self, text: str) -> dict:
        """Act on one crew request. Returns reply text, actions taken and any held order."""
        text = (text or "").strip()
        async with self._lock:
            box = self.toolbox
            box.emit({"type": "crew_message", "text": text})
            start = len(box.log)

            note = None
            reply = None
            mode = self.mode
            box.expire_pending()  # the server's ticker may already have done this
            expired, box.lapsed = box.lapsed, None
            asked, self.awaiting_officer = self.awaiting_officer, False
            officer = officer_name(text)
            # After "who is confirming?", a reply that is just a name counts as that officer's confirmation.
            confirming = is_confirmation(text) or (asked and officer is not None and not is_cancellation(text))
            if expired and confirming:
                note = (f"The held order '{expired.summary}' expired after {box.hold_timeout_s:g} s unconfirmed "
                        "and was not executed. Ask for the order again if it is still required.")
            elif box.pending and is_cancellation(text):
                cancelled = box.cancel_pending()
                note = f"The officer cancelled the held order '{cancelled.summary}'. It was not executed."
            elif box.pending and confirming and officer is None:
                self.awaiting_officer = True
                box.emit({"type": "officer_name_required", "summary": box.pending.summary})
                reply = f"Who is giving the confirmation? Only {OFFICERS_TEXT} can confirm: {box.pending.summary}."
            elif box.pending and confirming:
                summary = box.pending.summary
                result = await box.execute_pending(officer=officer)
                note = f"{officer} confirmed the held order '{summary}'. It has been executed. Result: {json.dumps(result)}"

            if reply is None and self.client is not None:
                try:
                    reply = await self._llm_turn(text, note)
                except Exception as exc:  # network, auth, server or protocol errors
                    log.warning("LLM turn failed, using scripted fallback: %s", exc)
                    box.emit({"type": "llm_error", "error": f"{type(exc).__name__}: {exc}"[:300]})
                    mode = "fallback"
            if reply is None:
                reply = await self.pilot.handle(text, note)

            reply = clean_reply(reply) or "Standing by."
            self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
            self.history = self.history[-2 * self.history_turns:]

            result = {
                "reply": reply,
                "actions": box.log[start:],
                "pending_confirmation": box.pending.summary if box.pending else None,
                "mode": mode,
            }
            box.emit({"type": "reply", "text": reply, "mode": mode, "pending_confirmation": result["pending_confirmation"]})
            return result

    async def _complete(self, messages: list[dict], tools: bool = True) -> Any:
        kwargs: dict = {"model": self.model, "messages": messages, "temperature": 0.2}
        if tools:
            kwargs["tools"] = ToolBox.schemas()
            kwargs["tool_choice"] = "auto"
        response = await asyncio.wait_for(self.client.chat.completions.create(**kwargs), self.timeout_s)
        return response.choices[0].message

    async def _llm_turn(self, text: str, note: str | None) -> str:
        user = text if not note else f"{text}\n\n[Ship's system: {note}]"
        messages: list[dict] = [{"role": "system", "content": system_prompt()}, *self.history, {"role": "user", "content": user}]

        for _ in range(self.max_rounds):
            msg = await self._complete(messages)
            if not msg.tool_calls:
                return msg.content or ""
            messages.append(_assistant_message(msg))
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                    if not isinstance(args, dict):
                        raise ValueError("arguments must be a JSON object")
                except ValueError as exc:
                    result = {"ok": False, "error": f"Could not parse arguments: {exc}"}
                else:
                    result = await self.toolbox.call(tc.function.name, args)
                messages.append(
                    {"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result)[:MAX_TOOL_RESULT_CHARS]}
                )

        messages.append({"role": "user", "content": "[Ship's system: action limit reached. Report to the crew now in one to three sentences.]"})
        msg = await self._complete(messages, tools=False)
        return msg.content or ""
