import json

import pytest

from hello_submarine.sim import SubmarineState, inject
from hello_submarine.sim.state import SUPPRESSION_SECONDS, normalise_compartment


def codes(state):
    return {(a["code"], a["compartment"]) for a in state.alerts()}


def test_quiet_boat_stays_quiet():
    state = SubmarineState()
    events = state.tick(120)
    assert events == []
    assert state.alerts() == []
    assert state.depth_m == pytest.approx(120.0)


def test_fire_grows_and_raises_alerts():
    state = SubmarineState()
    inject(state, "fire", "galley")
    state.tick(20)
    galley = state.compartment("galley")
    assert galley.fire > 15
    assert galley.temperature_c > 100
    assert galley.smoke > 20
    assert ("flame_detected", "galley") in codes(state)
    assert ("smoke", "galley") in codes(state)


def test_suppression_puts_fire_out_and_compartment_cools():
    state = SubmarineState()
    inject(state, "fire", "galley")
    state.tick(15)
    galley = state.compartment("galley")
    galley.ventilation = "off"
    galley.suppression_active = True
    galley.suppression_remaining = SUPPRESSION_SECONDS
    events = state.tick(SUPPRESSION_SECONDS)
    assert {"type": "fire_out", "compartment": "galley"} in events
    assert galley.fire == 0
    hot = galley.temperature_c
    state.tick(60)
    assert galley.temperature_c < hot
    assert galley.temperature_c < 60
    assert not galley.suppression_active


def test_emergency_exhaust_makes_suppression_less_effective():
    def run(mode):
        state = SubmarineState()
        inject(state, "fire", "galley")
        state.tick(30)
        galley = state.compartment("galley")
        galley.ventilation = mode
        galley.suppression_active = True
        galley.suppression_remaining = 5
        state.tick(5)
        return galley.fire

    assert run("off") < run("emergency_exhaust")


def test_smoke_spreads_unless_isolated():
    open_boat = SubmarineState()
    inject(open_boat, "fire", "galley")
    open_boat.tick(40)
    assert open_boat.compartment("berthing").smoke > 1

    shut_boat = SubmarineState()
    inject(shut_boat, "fire", "galley")
    shut_boat.compartment("galley").isolated = True
    shut_boat.tick(40)
    assert shut_boat.compartment("berthing").smoke == 0
    assert shut_boat.compartment("control_room").smoke == 0


def test_unchecked_fire_spreads_to_open_neighbour():
    state = SubmarineState()
    inject(state, "fire", "galley")
    events = state.tick(150)
    spread = [e for e in events if e["type"] == "fire_spread"]
    assert {"control_room", "berthing"} <= {e["compartment"] for e in spread}


def test_flooding_rises_then_valve_and_pump_recover():
    state = SubmarineState()
    inject(state, "flooding")
    state.tick(20)
    engine = state.compartment("engine_room")
    assert engine.water_level > 20
    assert ("flooding", "engine_room") in codes(state)

    engine.pump_running = True
    level = engine.water_level
    state.tick(10)
    assert engine.water_level > level  # pump alone cannot keep up at depth

    engine.sea_valve_open = False
    events = state.tick(120)
    assert engine.water_level == 0
    assert {"type": "compartment_dry", "compartment": "engine_room"} in events


def test_coolant_fault_standby_pump_and_scram():
    state = SubmarineState()
    inject(state, "coolant_pump_fault")
    state.tick(60)
    assert state.coolant_temp_c > 330
    assert ("coolant_high", "reactor") in codes(state)

    state.standby_coolant_pump = True
    state.tick(120)
    assert state.coolant_temp_c < 300

    battery = state.battery_percent
    state.scrammed = True
    state.ordered_speed_kn = 15
    state.tick(60)
    assert state.reactor_power == 0
    assert state.speed_kn <= 4.0
    assert state.battery_percent < battery


def test_helm_orders_and_emergency_blow():
    state = SubmarineState()
    state.ordered_depth_m = 60
    state.ordered_heading_deg = 350
    state.tick(60)
    assert state.depth_m == pytest.approx(60)
    assert state.heading_deg == pytest.approx(350)

    state.emergency_blow_active = True
    events = state.tick(30)
    assert state.depth_m == 0
    assert {"type": "surfaced"} in events
    assert not state.emergency_blow_active


def test_hydraulic_leak_and_isolation():
    state = SubmarineState()
    inject(state, "hydraulic_leak")
    state.tick(50)
    assert state.hydraulic_pressure_bar < 150
    state.hydraulic_isolated = True
    state.tick(120)
    assert 170 < state.hydraulic_pressure_bar <= 180


def test_o2_trip_and_sonar_contact():
    state = SubmarineState()
    inject(state, "o2_generator_trip")
    inject(state, "sonar_contact")
    state.tick(120)
    assert state.compartment("control_room").o2 < 19
    assert state.sonar_contacts[0]["range_m"] < 9000
    assert ("sonar_contact", "sonar_dome") in codes(state)


def test_unknown_casualty_and_compartment():
    state = SubmarineState()
    with pytest.raises(ValueError):
        inject(state, "kraken")
    with pytest.raises(KeyError):
        state.compartment("ballroom")


def test_compartment_aliases():
    assert normalise_compartment("Engine Room") == "engine_room"
    assert normalise_compartment("the galley") == "galley"
    assert normalise_compartment("mess") == "galley"
    assert normalise_compartment("ballroom") is None


def test_snapshot_is_json_serialisable():
    state = SubmarineState()
    inject(state, "fire")
    inject(state, "sonar_contact")
    state.tick(5)
    data = json.loads(json.dumps(state.snapshot()))
    assert set(data) == {"ship", "compartments", "alerts"}
    assert data["compartments"]["galley"]["flame_detector"] is True
