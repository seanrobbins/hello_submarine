"""Scripted pilot: keyword intents that drive the same tools as the LLM.

Used when no model is configured or the model cannot be reached, so a demo
never stalls. It reads the live simulation, so its answers are still true.
"""
from __future__ import annotations

import re

from ..sim.state import DISPLAY_NAMES
from .tools import ToolBox

WEAPONS = re.compile(r"\b(torpedo|missile|weapon|weapons|fire control|launch|shoot|sink (it|them|her)|attack|target)\b", re.I)
FIRE = re.compile(r"\b(fire|smoke|smoky|flame|flames|burning|burn|hot|smell)\b", re.I)
FLOOD = re.compile(r"\b(flood|flooding|water|leak|leaking|bilge|wet)\b", re.I)
REACTOR = re.compile(r"\b(reactor|coolant|core|radiation)\b", re.I)
AIR = re.compile(r"\b(oxygen|o2|co2|air|breathe|breathing|atmosphere|stuffy)\b", re.I)
HYDRAULIC = re.compile(r"\b(hydraulic|hydraulics|planes|steering|pressure)\b", re.I)
SONAR = re.compile(r"\b(sonar|contact|contacts|vessel|ship nearby|noise)\b", re.I)
SCRAM = re.compile(r"\b(scram|shut ?down the reactor)\b", re.I)
SURFACE = re.compile(r"\b(surface|emergency blow|blow (the )?ballast|blow main)\b", re.I)
HELM = re.compile(r"\b(depth|knots|speed|course|heading)\b", re.I)
STATUS = re.compile(r"\b(status|report|what'?s (wrong|happening|going on)|alarm|problem|sitrep|how are we)\b", re.I)
HELP = re.compile(r"\b(help|what can you do|who are you)\b", re.I)


def _replaces(result: dict) -> str:
    old = result.get("replaced_order")
    return f"This replaces the held order: {old}. " if old else ""


def _n(name: str) -> str:
    return DISPLAY_NAMES[name].lower()


class ScriptedPilot:
    def __init__(self, toolbox: ToolBox):
        self.box = toolbox

    @property
    def state(self):
        return self.box.state

    async def handle(self, text: str, note: str | None = None) -> str:
        if note and not any(p.search(text) for p in (WEAPONS, FIRE, FLOOD, SCRAM, SURFACE, HELM)):
            return self._confirmation_reply(note)
        if WEAPONS.search(text):
            return "I have no access to weapons or fire control. That is a decision for the commanding officer. I can give you sonar contacts and recommend a course."
        if SCRAM.search(text):
            return await self._held("reactor_scram", {"reason": "ordered by crew"}, "Recommend reactor SCRAM. Propulsion will drop to battery, 4 knots maximum. Say confirm to execute.")
        if SURFACE.search(text):
            return await self._surface()
        if HELM.search(text) and re.search(r"\d", text):
            return await self._helm(text)
        for pattern, action in ((FIRE, self._fire), (FLOOD, self._flood), (REACTOR, self._reactor),
                                (AIR, self._air), (HYDRAULIC, self._hydraulics), (SONAR, self._sonar)):
            if pattern.search(text):
                return await action()
        if STATUS.search(text):
            return await self._status()
        if HELP.search(text):
            return ("This is Dreadlittle, the ship's monitoring system. I can find and fight fires, control flooding, "
                    "watch the reactor and the atmosphere, and pass helm orders for officer confirmation.")
        return await self._status(prefix="I did not catch an order there. ")

    # ------------------------------------------------------------- casualties

    def _confirmation_reply(self, note: str) -> str:
        if "expired" in note:
            return "That order lapsed unconfirmed and was not executed. Give it again if it is still required."
        if "cancelled" in note:
            return "Order cancelled. Holding present course and depth."
        held = note.split("'")[1] if "'" in note else "the order"
        who = note.split(" confirmed", 1)[0]
        return f"Confirmed by {who}. {held} executed."

    async def _held(self, tool: str, args: dict, reply: str) -> str:
        result = await self.box.call(tool, args)
        if result.get("ok"):
            return result.get("note", "Already done.")
        return _replaces(result) + reply if result.get("status") else f"Unable. {result.get('error', '')}"

    async def _fire(self) -> str:
        await self.box.call("read_sensors", {"compartment": "all"})
        burning = [c for c in self.state.compartments.values() if c.fire > 3.0]
        if not burning:
            smoky = max(self.state.compartments.values(), key=lambda c: c.smoke)
            if smoky.smoke > 2:
                return f"No flame detected anywhere. Residual smoke {smoky.smoke:.0f} percent in the {_n(smoky.name)}, clearing on ventilation."
            return "No fire or smoke detected. All compartments normal."
        source = max(burning, key=lambda c: c.temperature_c)
        name = source.name
        await self.box.call("lookup_procedure", {"query": "FIRE-01"})
        await self.box.call("sound_alarm", {"alarm": "fire", "compartment": name})
        await self.box.call("make_announcement", {"message": f"Fire, fire, fire in the {_n(name)}. Crew to emergency stations. Clear the compartment."})
        await self.box.call("set_ventilation", {"compartment": name, "mode": "off"})
        await self.box.call("set_watertight_door", {"compartment": name, "position": "shut"})
        await self.box.call("activate_fire_suppression", {"compartment": name})
        reading = await self.box.call("wait_and_observe", {"seconds": 8, "compartment": name})
        if reading["sensors"]["flame_detector"]:
            await self.box.call("activate_fire_suppression", {"compartment": name})
            reading = await self.box.call("wait_and_observe", {"seconds": 8, "compartment": name})
        temp = reading["sensors"]["temperature_c"]
        others = [c for c in burning if c.name != name]
        if reading["sensors"]["flame_detector"]:
            return (f"Fire in the {_n(name)} is still burning after both suppression charges, {temp:.0f} C. "
                    "Recommend emergency surface. Say surface to prepare the order.")
        await self.box.call("set_ventilation", {"compartment": name, "mode": "emergency_exhaust"})
        reply = (f"Fire was in the {_n(name)}. Ventilation secured, doors shut, suppression discharged. "
                 f"Fire is out, temperature {temp:.0f} C and falling. Desmoking now.")
        if others:
            reply += f" Flame also detected in the {_n(others[0].name)}."
        return reply

    async def _flood(self) -> str:
        await self.box.call("read_sensors", {"compartment": "all"})
        wet = [c for c in self.state.compartments.values() if c.water_level > 2.0 or (c.leak_rate > 0 and c.sea_valve_open)]
        if not wet:
            return "No flooding. All bilge levels normal."
        comp = max(wet, key=lambda c: c.water_level)
        name = comp.name
        await self.box.call("lookup_procedure", {"query": "FLOOD-01"})
        await self.box.call("sound_alarm", {"alarm": "flooding", "compartment": name})
        await self.box.call("make_announcement", {"message": f"Flooding in the {_n(name)}."})
        await self.box.call("set_watertight_door", {"compartment": name, "position": "shut"})
        await self.box.call("set_valve", {"valve": "seawater_isolation", "position": "shut", "compartment": name})
        await self.box.call("run_bilge_pump", {"compartment": name, "state": "on"})
        before = comp.water_level
        reading = await self.box.call("wait_and_observe", {"seconds": 10, "compartment": name})
        level = reading["sensors"]["bilge_level_percent"]
        trend = "falling" if level < before else "still rising"
        return (f"Flooding in the {_n(name)} from a seawater pipe. Doors shut, seawater isolated, bilge pump running. "
                f"Level {level:.0f} percent and {trend}.")

    async def _reactor(self) -> str:
        await self.box.call("get_ship_status", {})
        s = self.state
        if s.coolant_temp_c <= 315 and not s.coolant_pump_fault:
            return f"Reactor normal. Power {s.reactor_power:.0f} percent, coolant {s.coolant_temp_c:.0f} C."
        await self.box.call("lookup_procedure", {"query": "RX-01"})
        await self.box.call("make_announcement", {"message": "Reactor coolant temperature high, engineering to the reactor control station."})
        if not s.standby_coolant_pump:
            await self.box.call("operate_equipment", {"equipment": "standby_coolant_pump", "action": "start"})
        before = s.coolant_temp_c
        await self.box.call("wait_and_observe", {"seconds": 10, "compartment": "reactor"})
        trend = "falling" if s.coolant_temp_c < before else "not yet falling"
        reply = f"Main coolant pump fault. Standby pump started. Coolant {s.coolant_temp_c:.0f} C and {trend}."
        if s.coolant_temp_c > 340 and s.coolant_temp_c >= before:
            reply += " Recommend reactor SCRAM if it does not turn in the next minute."
        return reply

    async def _air(self) -> str:
        await self.box.call("get_ship_status", {})
        s = self.state
        low = min(c.o2 for c in s.compartments.values())
        if s.o2_generator_on and s.co2_scrubber_on and low >= 19.0:
            return f"Atmosphere normal. Oxygen {low:.1f} percent, generator and scrubber running."
        await self.box.call("lookup_procedure", {"query": "ATM-01"})
        actions = []
        if not s.o2_generator_on:
            await self.box.call("operate_equipment", {"equipment": "o2_generator", "action": "start"})
            actions.append("oxygen generator restarted")
        if not s.co2_scrubber_on:
            await self.box.call("operate_equipment", {"equipment": "co2_scrubber", "action": "start"})
            actions.append("CO2 scrubber restarted")
        if low < 19.0:
            await self.box.call("operate_equipment", {"equipment": "oxygen_candles", "action": "light"})
            actions.append("oxygen candles lit")
        await self.box.call("wait_and_observe", {"seconds": 5})
        low = min(c.o2 for c in s.compartments.values())
        return f"Oxygen generator had tripped. {', '.join(actions).capitalize()}. Lowest oxygen now {low:.1f} percent."

    async def _hydraulics(self) -> str:
        await self.box.call("get_ship_status", {})
        s = self.state
        if not s.hydraulic_leak:
            return f"Hydraulics normal at {s.hydraulic_pressure_bar:.0f} bar."
        await self.box.call("lookup_procedure", {"query": "HYD-01"})
        if not s.hydraulic_isolated:
            await self.box.call("set_valve", {"valve": "hydraulic_isolation", "position": "shut"})
        await self.box.call("wait_and_observe", {"seconds": 10})
        return (f"Hydraulic leak isolated, backup loop holding {s.hydraulic_pressure_bar:.0f} bar. "
                "Recommend no large depth changes until it is repaired. Watch the engine room for oil mist.")

    async def _sonar(self) -> str:
        await self.box.call("get_ship_status", {})
        contacts = self.state.sonar_contacts
        if not contacts:
            return "Sonar holds no contacts."
        c = contacts[0]
        await self.box.call("lookup_procedure", {"query": "SON-01"})
        closing = " and closing" if c.get("closing_mps", 0) > 0 else ""
        return (f"Sonar contact {c['id']}, {c['classification']}, bearing {c['bearing_deg']:03.0f}, "
                f"range {c['range_m']:.0f} metres{closing}. Recommend we stay deep and turn away to open the range.")

    async def _surface(self) -> str:
        await self.box.call("lookup_procedure", {"query": "NAV-01"})
        await self.box.call("get_ship_status", {})
        near = [c for c in self.state.sonar_contacts if c["range_m"] < 2000]
        warn = f" Caution, contact {near[0]['id']} at {near[0]['range_m']:.0f} metres." if near else " Sonar shows no close surface contacts."
        return await self._held("emergency_blow", {"reason": "ordered by crew"}, "Recommend emergency blow." + warn + " Say confirm to execute.")

    async def _helm(self, text: str) -> str:
        args: dict = {}
        for key, pattern in (("depth_m", r"depth\D{0,12}(\d+)"), ("speed_kn", r"(\d+)\s*knots|speed\D{0,6}(\d+)"),
                             ("heading_deg", r"(?:course|heading)\D{0,6}(\d+)")):
            m = re.search(pattern, text, re.I)
            if m:
                args[key] = float(next(g for g in m.groups() if g))
        if not args:
            return "Say the order with a number, for example make depth 60 metres."
        result = await self.box.call("order_helm", args)
        if result.get("status") == "awaiting_officer_confirmation":
            return f"{_replaces(result)}{result['held_order']}. Say confirm to execute."
        return f"Unable. {result.get('error', '')}"

    async def _status(self, prefix: str = "") -> str:
        data = await self.box.call("get_ship_status", {})
        alerts = [a for a in data["alerts"] if a["severity"] != "info"]
        s = self.state
        if any(a["code"] in ("flame_detected", "smoke") for a in alerts):
            return prefix + await self._fire()
        if any(a["code"] == "flooding" for a in alerts) or any(c.leak_rate > 0 and c.sea_valve_open for c in s.compartments.values()):
            return prefix + await self._flood()
        if s.coolant_pump_fault and not s.standby_coolant_pump or any(a["code"] == "coolant_high" for a in alerts):
            return prefix + await self._reactor()
        if not s.o2_generator_on or any(a["code"] == "low_oxygen" for a in alerts):
            return prefix + await self._air()
        if s.hydraulic_leak and not s.hydraulic_isolated:
            return prefix + await self._hydraulics()
        ship = data["ship"]
        line = (f"Depth {ship['depth_m']:.0f} metres, speed {ship['speed_kn']:.0f} knots, course {ship['heading_deg']:03.0f}. "
                f"Reactor {ship['reactor_power_percent']:.0f} percent.")
        if s.sonar_contacts:
            line += f" One sonar contact, {s.sonar_contacts[0]['id']}."
        if not alerts:
            line += " All systems normal."
        else:
            line += f" {alerts[0]['message']}."
        return prefix + line
