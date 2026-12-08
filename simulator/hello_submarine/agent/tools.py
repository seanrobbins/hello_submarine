"""Tools the ship's AI can call, with authority tiers enforced in code.

Every call goes through ToolBox.call, which emits `tool_start` and
`tool_result` events so the display can animate what the agent is doing.
"""
from __future__ import annotations

import inspect
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from ..knowledge import PROCEDURES, find_procedure
from ..sim.state import (
    COMPARTMENTS,
    DISPLAY_NAMES,
    SUPPRESSION_SECONDS,
    VENTILATION_MODES,
    SubmarineState,
)

AUTONOMOUS = "autonomous"
ACT_AND_REPORT = "act_and_report"
CONFIRM = "officer_confirmation"

MAX_WAIT_S = 15.0
HOLD_TIMEOUT_S = 60.0
CONFIRMING_OFFICERS = ("John", "Paul", "George", "Ringo")  # the only people who can confirm a held order
OFFICERS_TEXT = ", ".join(CONFIRMING_OFFICERS[:-1]) + " or " + CONFIRMING_OFFICERS[-1]
ALARMS = ("fire", "flooding", "collision", "general", "radiation", "silence")

Emit = Callable[[dict], None]
Advance = Callable[[float], Awaitable[list[dict]]]


class ToolError(Exception):
    """A tool was called with arguments it cannot act on."""


@dataclass
class PendingAction:
    tool: str
    args: dict
    summary: str
    held_at: float = 0.0


def _compartment_param(description: str, allow_all: bool = False) -> dict:
    values = COMPARTMENTS + (["all"] if allow_all else [])
    return {"type": "string", "enum": values, "description": description}


def _fn(name: str, description: str, properties: dict | None = None, required: list[str] | None = None) -> dict:
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties or {},
            "required": required or [],
        },
    }


TOOL_SPECS: list[tuple[str, dict]] = [
    (AUTONOMOUS, _fn(
        "get_ship_status",
        "Depth, speed, heading, reactor and coolant, battery, hydraulics, life support, sonar contacts and all active alerts.",
    )),
    (AUTONOMOUS, _fn(
        "read_sensors",
        "Read the sensors in one compartment, or 'all' for a summary of every compartment.",
        {"compartment": _compartment_param("Compartment to read, or 'all'.", allow_all=True)},
        ["compartment"],
    )),
    (AUTONOMOUS, _fn(
        "lookup_procedure",
        "Fetch a casualty procedure from the ship's manual by id (e.g. FIRE-01) or by describing the problem.",
        {"query": {"type": "string", "description": "Procedure id or a short description of the casualty."}},
        ["query"],
    )),
    (AUTONOMOUS, _fn(
        "sound_alarm",
        "Sound an alarm throughout the boat, optionally for a compartment. Use 'silence' to clear alarms.",
        {
            "alarm": {"type": "string", "enum": list(ALARMS)},
            "compartment": _compartment_param("Compartment the alarm refers to (optional)."),
        },
        ["alarm"],
    )),
    (AUTONOMOUS, _fn(
        "make_announcement",
        "Announce a message to the crew over the main broadcast.",
        {"message": {"type": "string", "description": "What to announce, in naval phraseology."}},
        ["message"],
    )),
    (AUTONOMOUS, _fn(
        "wait_and_observe",
        f"Let time pass (1 to {MAX_WAIT_S:.0f} seconds) so an action can take effect, then return fresh readings.",
        {
            "seconds": {"type": "number", "description": "How long to wait."},
            "compartment": _compartment_param("Compartment to re-read afterwards (optional)."),
        },
        ["seconds"],
    )),
    (ACT_AND_REPORT, _fn(
        "activate_fire_suppression",
        "Discharge the fixed fire suppression system in a compartment. Two charges per compartment. Less effective with ventilation running.",
        {"compartment": _compartment_param("Compartment to discharge into.")},
        ["compartment"],
    )),
    (ACT_AND_REPORT, _fn(
        "set_ventilation",
        "Set ventilation for a compartment: normal, off (starves a fire), or emergency_exhaust (clears smoke).",
        {
            "compartment": _compartment_param("Compartment."),
            "mode": {"type": "string", "enum": list(VENTILATION_MODES)},
        },
        ["compartment", "mode"],
    )),
    (ACT_AND_REPORT, _fn(
        "set_watertight_door",
        "Shut or open the watertight doors of a compartment. Shut doors stop smoke, fire and water spreading.",
        {
            "compartment": _compartment_param("Compartment."),
            "position": {"type": "string", "enum": ["shut", "open"]},
        },
        ["compartment", "position"],
    )),
    (ACT_AND_REPORT, _fn(
        "run_bilge_pump",
        "Start or stop the bilge pump in a compartment.",
        {
            "compartment": _compartment_param("Compartment."),
            "state": {"type": "string", "enum": ["on", "off"]},
        },
        ["compartment", "state"],
    )),
    (ACT_AND_REPORT, _fn(
        "set_valve",
        "Operate a valve. seawater_isolation (needs a compartment) stops a seawater pipe leak; hydraulic_isolation isolates a hydraulic leak.",
        {
            "valve": {"type": "string", "enum": ["seawater_isolation", "hydraulic_isolation"]},
            "position": {"type": "string", "enum": ["shut", "open"]},
            "compartment": _compartment_param("Compartment, for seawater_isolation."),
        },
        ["valve", "position"],
    )),
    (ACT_AND_REPORT, _fn(
        "operate_equipment",
        "Operate standby equipment: standby_coolant_pump (start/stop), o2_generator (start/stop), co2_scrubber (start/stop), oxygen_candles (light).",
        {
            "equipment": {
                "type": "string",
                "enum": ["standby_coolant_pump", "o2_generator", "co2_scrubber", "oxygen_candles"],
            },
            "action": {"type": "string", "enum": ["start", "stop", "light"]},
        },
        ["equipment", "action"],
    )),
    (CONFIRM, _fn(
        "order_helm",
        "Order a new depth, speed and/or heading. REQUIRES OFFICER CONFIRMATION: the order is held until an officer confirms.",
        {
            "depth_m": {"type": "number", "description": "Ordered depth in metres (0-400)."},
            "speed_kn": {"type": "number", "description": "Ordered speed in knots (0-25)."},
            "heading_deg": {"type": "number", "description": "Ordered heading in degrees (0-359)."},
        },
    )),
    (CONFIRM, _fn(
        "reactor_scram",
        "Emergency shutdown of the reactor. REQUIRES OFFICER CONFIRMATION.",
        {"reason": {"type": "string"}},
        ["reason"],
    )),
    (CONFIRM, _fn(
        "emergency_blow",
        "Blow main ballast and emergency surface. Last resort. REQUIRES OFFICER CONFIRMATION.",
        {"reason": {"type": "string"}},
        ["reason"],
    )),
]

TIERS: dict[str, str] = {spec["name"]: tier for tier, spec in TOOL_SPECS}


def _number(value: Any, name: str, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ToolError(f"{name} must be a number") from None
    if not low <= number <= high:
        raise ToolError(f"{name} must be between {low:g} and {high:g}")
    return number


class ToolBox:
    def __init__(
        self,
        state: SubmarineState,
        emit: Emit | None = None,
        advance: Advance | None = None,
        *,
        hold_timeout_s: float = HOLD_TIMEOUT_S,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.state = state
        self.emit: Emit = emit or (lambda event: None)
        self._advance = advance
        # Held orders lapse after this many real seconds: it measures the officer's response, not simulated time.
        self.hold_timeout_s = hold_timeout_s
        self.clock = clock
        self.pending: PendingAction | None = None
        self.lapsed: PendingAction | None = None  # last order that expired, until the next crew message
        self.announcements: list[str] = []
        self.log: list[dict] = []

    # ------------------------------------------------------------------ public

    @staticmethod
    def schemas() -> list[dict]:
        """Tool definitions in OpenAI chat-completions format."""
        return [{"type": "function", "function": spec} for _, spec in TOOL_SPECS]

    async def call(self, name: str, args: dict | None = None, *, confirmed: bool = False) -> dict:
        args = dict(args or {})
        tier = TIERS.get(name)
        self.emit({"type": "tool_start", "tool": name, "args": args, "tier": tier})
        if tier is None:
            result = {"ok": False, "error": f"No such tool '{name}'. You have no weapons or external communications tools."}
        else:
            handler = getattr(self, f"_t_{name}")
            try:
                if tier == CONFIRM:
                    result = handler(confirmed=confirmed, **args)
                else:
                    result = handler(**args)
                if inspect.isawaitable(result):
                    result = await result
            except ToolError as exc:
                result = {"ok": False, "error": str(exc)}
            except KeyError as exc:
                result = {"ok": False, "error": str(exc.args[0]) if exc.args else "unknown compartment"}
            except TypeError as exc:
                result = {"ok": False, "error": f"Bad arguments: {exc}"}
        self.emit({"type": "tool_result", "tool": name, "args": args, "tier": tier, "result": result})
        self.log.append({"tool": name, "args": args, "tier": tier, "result": result})
        return result

    async def execute_pending(self, officer: str | None = None) -> dict | None:
        """Run the held action after an officer has confirmed it."""
        pending, self.pending = self.pending, None
        if pending is None:
            return None
        self.emit({"type": "confirmation_given", "tool": pending.tool, "summary": pending.summary, "officer": officer})
        return await self.call(pending.tool, pending.args, confirmed=True)

    def cancel_pending(self) -> PendingAction | None:
        pending, self.pending = self.pending, None
        if pending:
            self.emit({"type": "confirmation_cancelled", "tool": pending.tool, "summary": pending.summary})
        return pending

    def expire_pending(self) -> PendingAction | None:
        """Drop the held order if no officer has confirmed it within hold_timeout_s. Returns it if it lapsed."""
        pending = self.pending
        if pending is None or self.clock() - pending.held_at < self.hold_timeout_s:
            return None
        self.pending, self.lapsed = None, pending
        self.emit({"type": "confirmation_expired", "tool": pending.tool, "summary": pending.summary,
                   "timeout_s": self.hold_timeout_s})
        return pending

    async def advance(self, seconds: float) -> list[dict]:
        if self._advance:
            return await self._advance(seconds)
        return self.state.tick(seconds)

    # ---------------------------------------------------------------- helpers

    def _hold(self, tool: str, args: dict, summary: str) -> dict:
        replaced = self.pending
        if replaced is not None:
            self.emit({"type": "confirmation_replaced", "tool": replaced.tool, "summary": replaced.summary, "by": summary})
        self.pending = PendingAction(tool, args, summary, held_at=self.clock())
        self.emit({"type": "confirmation_required", "tool": tool, "summary": summary})
        result = {
            "ok": False,
            "status": "awaiting_officer_confirmation",
            "held_order": summary,
            "instruction": "This order is held. Tell the crew what you recommend and why, and ask "
            f"{OFFICERS_TEXT} to confirm it, giving their name. The system executes it automatically on confirmation. Do not say it has happened. "
            f"It lapses if not confirmed within {self.hold_timeout_s:g} seconds.",
        }
        if replaced is not None:
            result["replaced_order"] = replaced.summary
            result["instruction"] += f" Tell the crew it replaces the earlier held order '{replaced.summary}', which is no longer held."
        return result

    # ----------------------------------------------------------------- tools

    def _t_get_ship_status(self) -> dict:
        return {
            "ok": True,
            "ship": self.state.ship_status(),
            "alerts": self.state.alerts(),
            "held_order_awaiting_confirmation": self.pending.summary if self.pending else None,
        }

    def _t_read_sensors(self, compartment: str = "all") -> dict:
        if compartment == "all":
            summary = {}
            for name, comp in self.state.compartments.items():
                s = comp.sensors()
                summary[name] = {
                    "temperature_c": s["temperature_c"],
                    "smoke_percent": s["smoke_percent"],
                    "flame_detector": s["flame_detector"],
                    "bilge_level_percent": s["bilge_level_percent"],
                    "o2_percent": s["o2_percent"],
                    "co2_percent": s["co2_percent"],
                    "radiation_usv_h": s["radiation_usv_h"],
                    "watertight_doors": s["watertight_doors"],
                }
            return {"ok": True, "compartments": summary, "alerts": self.state.alerts()}
        comp = self.state.compartment(compartment)
        return {"ok": True, "display_name": DISPLAY_NAMES[comp.name], **comp.sensors()}

    def _t_lookup_procedure(self, query: str) -> dict:
        proc = find_procedure(query)
        if proc is None:
            return {"ok": False, "error": "No matching procedure.", "available": sorted(PROCEDURES)}
        return {"ok": True, "id": proc.id, "title": proc.title, "text": proc.text}

    def _t_sound_alarm(self, alarm: str, compartment: str | None = None) -> dict:
        if alarm not in ALARMS:
            raise ToolError(f"alarm must be one of {', '.join(ALARMS)}")
        if alarm == "silence":
            self.state.general_alarm = None
            for comp in self.state.compartments.values():
                comp.alarm = False
            return {"ok": True, "alarms": "silenced"}
        self.state.general_alarm = alarm
        where = None
        if compartment:
            comp = self.state.compartment(compartment)
            comp.alarm = True
            where = comp.name
        return {"ok": True, "alarm": alarm, "compartment": where}

    def _t_make_announcement(self, message: str) -> dict:
        message = str(message).strip()
        if not message:
            raise ToolError("message is empty")
        self.announcements.append(message)
        self.emit({"type": "announcement", "message": message})
        return {"ok": True, "announced": message}

    async def _t_wait_and_observe(self, seconds: float = 5, compartment: str | None = None) -> dict:
        try:
            seconds = float(seconds)
        except (TypeError, ValueError):
            seconds = 5.0
        seconds = max(1.0, min(MAX_WAIT_S, seconds))
        comp = self.state.compartment(compartment) if compartment else None
        events = await self.advance(seconds)
        result: dict = {"ok": True, "waited_s": seconds, "events": events}
        if comp is not None:
            result["sensors"] = comp.sensors()
        result["alerts"] = self.state.alerts()
        return result

    def _t_activate_fire_suppression(self, compartment: str) -> dict:
        comp = self.state.compartment(compartment)
        if comp.suppression_active:
            return {"ok": True, "note": "Suppression is already discharging.", "seconds_remaining": round(comp.suppression_remaining)}
        if comp.suppression_charges <= 0:
            raise ToolError(f"No suppression charges left in {DISPLAY_NAMES[comp.name]}")
        comp.suppression_charges -= 1
        comp.suppression_active = True
        comp.suppression_remaining = SUPPRESSION_SECONDS
        result = {
            "ok": True,
            "compartment": comp.name,
            "discharging_for_s": SUPPRESSION_SECONDS,
            "charges_left": comp.suppression_charges,
        }
        if comp.ventilation != "off":
            result["warning"] = f"Ventilation is {comp.ventilation}; suppression is less effective until it is secured."
        return result

    def _t_set_ventilation(self, compartment: str, mode: str) -> dict:
        if mode not in VENTILATION_MODES:
            raise ToolError(f"mode must be one of {', '.join(VENTILATION_MODES)}")
        comp = self.state.compartment(compartment)
        comp.ventilation = mode
        return {"ok": True, "compartment": comp.name, "ventilation": mode}

    def _t_set_watertight_door(self, compartment: str, position: str) -> dict:
        if position not in ("shut", "open"):
            raise ToolError("position must be shut or open")
        comp = self.state.compartment(compartment)
        comp.isolated = position == "shut"
        return {"ok": True, "compartment": comp.name, "watertight_doors": position}

    def _t_run_bilge_pump(self, compartment: str, state: str) -> dict:
        if state not in ("on", "off"):
            raise ToolError("state must be on or off")
        comp = self.state.compartment(compartment)
        comp.pump_running = state == "on"
        return {"ok": True, "compartment": comp.name, "bilge_pump": "running" if comp.pump_running else "stopped"}

    def _t_set_valve(self, valve: str, position: str, compartment: str | None = None) -> dict:
        if position not in ("shut", "open"):
            raise ToolError("position must be shut or open")
        if valve == "seawater_isolation":
            if not compartment:
                raise ToolError("seawater_isolation needs a compartment")
            comp = self.state.compartment(compartment)
            comp.sea_valve_open = position == "open"
            return {"ok": True, "valve": valve, "compartment": comp.name, "position": position}
        if valve == "hydraulic_isolation":
            self.state.hydraulic_isolated = position == "shut"
            return {"ok": True, "valve": valve, "position": position}
        raise ToolError("valve must be seawater_isolation or hydraulic_isolation")

    def _t_operate_equipment(self, equipment: str, action: str) -> dict:
        s = self.state
        if equipment == "oxygen_candles":
            if action != "light":
                raise ToolError("oxygen_candles can only be lit")
            for comp in s.compartments.values():
                comp.o2 = min(20.9, comp.o2 + 1.0)
            return {"ok": True, "equipment": equipment, "effect": "oxygen raised about 1 percent boat-wide"}
        if action not in ("start", "stop"):
            raise ToolError("action must be start or stop")
        on = action == "start"
        if equipment == "standby_coolant_pump":
            s.standby_coolant_pump = on
        elif equipment == "o2_generator":
            s.o2_generator_on = on
            if on:
                s.o2_generator_fault = False
        elif equipment == "co2_scrubber":
            s.co2_scrubber_on = on
        else:
            raise ToolError("unknown equipment")
        return {"ok": True, "equipment": equipment, "state": "running" if on else "stopped"}

    def _t_order_helm(self, confirmed: bool, depth_m=None, speed_kn=None, heading_deg=None) -> dict:
        s = self.state
        order: dict = {}
        if depth_m is not None:
            order["depth_m"] = _number(depth_m, "depth_m", 0, 400)
        if speed_kn is not None:
            order["speed_kn"] = _number(speed_kn, "speed_kn", 0, 25)
        if heading_deg is not None:
            order["heading_deg"] = _number(heading_deg, "heading_deg", 0, 360) % 360
        if not order:
            raise ToolError("give at least one of depth_m, speed_kn, heading_deg")
        parts = []
        if "depth_m" in order:
            parts.append(f"make depth {order['depth_m']:.0f} metres")
        if "speed_kn" in order:
            parts.append(f"speed {order['speed_kn']:.0f} knots")
        if "heading_deg" in order:
            parts.append(f"come to course {order['heading_deg']:03.0f}")
        summary = "Helm: " + ", ".join(parts)
        if not confirmed:
            return self._hold("order_helm", order, summary)
        if "depth_m" in order:
            s.ordered_depth_m = order["depth_m"]
        if "speed_kn" in order:
            s.ordered_speed_kn = order["speed_kn"]
        if "heading_deg" in order:
            s.ordered_heading_deg = order["heading_deg"]
        result = {"ok": True, "status": "executed", "order": summary}
        if "speed_kn" in order and order["speed_kn"] > s.max_speed_kn:
            result["warning"] = f"Speed limited to {s.max_speed_kn:.0f} knots while the reactor is shut down."
        return result

    def _t_reactor_scram(self, confirmed: bool, reason: str = "") -> dict:
        if self.state.scrammed:
            return {"ok": True, "note": "Reactor is already shut down."}
        if not confirmed:
            return self._hold("reactor_scram", {"reason": reason}, f"Reactor SCRAM ({reason or 'no reason given'})")
        self.state.scrammed = True
        self.state.ordered_speed_kn = min(self.state.ordered_speed_kn, 4.0)
        return {"ok": True, "status": "executed", "effect": "Reactor shut down. Propulsion on battery, maximum 4 knots."}

    def _t_emergency_blow(self, confirmed: bool, reason: str = "") -> dict:
        if self.state.emergency_blow_active or self.state.depth_m <= 0:
            return {"ok": True, "note": "Already surfacing or on the surface."}
        if not confirmed:
            return self._hold("emergency_blow", {"reason": reason}, f"Emergency blow ({reason or 'no reason given'})")
        self.state.emergency_blow_active = True
        return {"ok": True, "status": "executed", "effect": "Main ballast blowing. Boat rising to the surface."}
