"""Casualties the instructor can inject into the simulated boat."""
from __future__ import annotations

from .state import SubmarineState

CASUALTIES: dict[str, dict] = {
    "fire": {
        "label": "Fire",
        "description": "A fire breaks out in a compartment.",
        "default_compartment": "galley",
        "takes_compartment": True,
    },
    "flooding": {
        "label": "Flooding",
        "description": "A seawater cooling pipe ruptures and the compartment starts to flood.",
        "default_compartment": "engine_room",
        "takes_compartment": True,
    },
    "coolant_pump_fault": {
        "label": "Coolant pump fault",
        "description": "The main reactor coolant pump degrades and coolant temperature climbs.",
        "default_compartment": "reactor",
        "takes_compartment": False,
    },
    "o2_generator_trip": {
        "label": "O2 generator trip",
        "description": "The oxygen generator trips off line and oxygen slowly falls.",
        "default_compartment": "engine_room",
        "takes_compartment": False,
    },
    "hydraulic_leak": {
        "label": "Hydraulic leak",
        "description": "A hydraulic line leaks and system pressure drops.",
        "default_compartment": "engine_room",
        "takes_compartment": False,
    },
    "sonar_contact": {
        "label": "Sonar contact",
        "description": "An unidentified surface contact appears, closing.",
        "default_compartment": "sonar_dome",
        "takes_compartment": False,
    },
}


def inject(state: SubmarineState, kind: str, compartment: str | None = None) -> dict:
    """Apply a casualty to the state. Returns a description of what was injected."""
    if kind not in CASUALTIES:
        raise ValueError(f"Unknown casualty '{kind}'. Valid: {', '.join(CASUALTIES)}")
    spec = CASUALTIES[kind]
    target = compartment if (compartment and spec["takes_compartment"]) else spec["default_compartment"]
    comp = state.compartment(target)

    if kind == "fire":
        comp.fire = max(comp.fire, 15.0)
    elif kind == "flooding":
        comp.leak_rate = 1.5
        comp.sea_valve_open = True
    elif kind == "coolant_pump_fault":
        state.coolant_pump_fault = True
    elif kind == "o2_generator_trip":
        state.o2_generator_on = False
        state.o2_generator_fault = True
    elif kind == "hydraulic_leak":
        state.hydraulic_leak = True
        state.hydraulic_isolated = False
    elif kind == "sonar_contact":
        number = len(state.sonar_contacts) + 1
        state.sonar_contacts.append(
            {
                "id": f"S{number}",
                "classification": "unidentified surface vessel",
                "bearing_deg": 310.0,
                "range_m": 9000.0,
                "closing_mps": 6.0,
            }
        )

    return {"type": "casualty", "kind": kind, "compartment": comp.name, "label": spec["label"]}
