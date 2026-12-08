import json

from hello_submarine.agent.tools import CONFIRM, TIERS, ToolBox
from hello_submarine.knowledge import PROCEDURES, find_procedure, system_prompt
from hello_submarine.sim import SubmarineState, inject


def make():
    events = []
    box = ToolBox(SubmarineState(), emit=events.append)
    return box, events


def test_schemas_are_valid_openai_tools():
    schemas = ToolBox.schemas()
    assert len(schemas) == len(TIERS) >= 14
    for tool in schemas:
        assert tool["type"] == "function"
        assert tool["function"]["parameters"]["type"] == "object"
        assert hasattr(ToolBox, f"_t_{tool['function']['name']}")
    json.dumps(schemas)


def test_knowledge_loads_and_matches():
    assert {"FIRE-01", "FLOOD-01", "RX-01", "RX-02", "ATM-01", "HYD-01", "NAV-01", "NAV-02", "SON-01"} <= set(PROCEDURES)
    assert find_procedure("fire-01").id == "FIRE-01"
    assert find_procedure("smoke coming from the galley").id == "FIRE-01"
    assert find_procedure("water in the engine room").id == "FLOOD-01"
    assert find_procedure("coolant temperature rising").id == "RX-01"
    assert find_procedure("emergency blow").id == "NAV-01"
    prompt = system_prompt()
    assert "FIRE-01: Fire in a compartment" in prompt and "{procedure_index}" not in prompt


async def test_full_fire_response_puts_fire_out():
    box, events = make()
    inject(box.state, "fire", "galley")
    box.state.tick(10)
    sensors = await box.call("read_sensors", {"compartment": "all"})
    assert sensors["compartments"]["galley"]["flame_detector"] is True
    assert (await box.call("sound_alarm", {"alarm": "fire", "compartment": "galley"}))["ok"]
    assert (await box.call("set_ventilation", {"compartment": "galley", "mode": "off"}))["ok"]
    assert (await box.call("set_watertight_door", {"compartment": "galley", "position": "shut"}))["ok"]
    result = await box.call("activate_fire_suppression", {"compartment": "galley"})
    assert result["ok"] and "warning" not in result
    observed = await box.call("wait_and_observe", {"seconds": 10, "compartment": "galley"})
    assert observed["sensors"]["flame_detector"] is False
    assert {"type": "fire_out", "compartment": "galley"} in observed["events"]
    starts = [e["tool"] for e in events if e["type"] == "tool_start"]
    assert starts[0] == "read_sensors" and starts[-1] == "wait_and_observe"
    assert len([e for e in events if e["type"] == "tool_result"]) == len(starts)


async def test_suppression_warns_with_ventilation_and_runs_out():
    box, _ = make()
    first = await box.call("activate_fire_suppression", {"compartment": "engine_room"})
    assert "warning" in first
    box.state.tick(25)
    await box.call("activate_fire_suppression", {"compartment": "engine_room"})
    box.state.tick(25)
    third = await box.call("activate_fire_suppression", {"compartment": "engine_room"})
    assert not third["ok"] and "No suppression charges" in third["error"]


async def test_gated_tools_hold_until_confirmed():
    box, events = make()
    for name in ("order_helm", "reactor_scram", "emergency_blow"):
        assert TIERS[name] == CONFIRM

    held = await box.call("reactor_scram", {"reason": "coolant 350 C"})
    assert held["status"] == "awaiting_officer_confirmation"
    assert box.state.scrammed is False
    assert box.pending.tool == "reactor_scram"
    assert any(e["type"] == "confirmation_required" for e in events)

    done = await box.execute_pending()
    assert done["status"] == "executed"
    assert box.state.scrammed is True and box.pending is None


async def test_new_held_order_replaces_the_old_one_with_a_warning():
    box, events = make()
    await box.call("order_helm", {"depth_m": 60})
    held = await box.call("reactor_scram", {"reason": "coolant 350 C"})
    assert held["replaced_order"] == "Helm: make depth 60 metres"
    assert "no longer held" in held["instruction"]
    assert box.pending.tool == "reactor_scram"
    replaced = [e for e in events if e["type"] == "confirmation_replaced"]
    assert replaced and replaced[0]["summary"] == "Helm: make depth 60 metres"


async def test_held_order_expires_after_timeout():
    now = [500.0]
    events = []
    box = ToolBox(SubmarineState(), emit=events.append, hold_timeout_s=30, clock=lambda: now[0])
    await box.call("emergency_blow", {"reason": "test"})
    now[0] += 29
    assert box.expire_pending() is None and box.pending is not None
    now[0] += 2
    lapsed = box.expire_pending()
    assert lapsed.tool == "emergency_blow" and box.pending is None
    assert [e for e in events if e["type"] == "confirmation_expired"][0]["timeout_s"] == 30
    assert await box.execute_pending() is None
    assert box.state.emergency_blow_active is False


async def test_model_cannot_bypass_gate_with_extra_args():
    box, _ = make()
    result = await box.call("emergency_blow", {"reason": "test", "confirmed": True})
    assert result["ok"] is False
    assert box.state.emergency_blow_active is False


async def test_helm_validation_and_cancel():
    box, _ = make()
    bad = await box.call("order_helm", {"depth_m": 900})
    assert not bad["ok"] and "between" in bad["error"]
    held = await box.call("order_helm", {"depth_m": "60", "heading_deg": 350})
    assert held["held_order"] == "Helm: make depth 60 metres, come to course 350"
    assert box.cancel_pending().tool == "order_helm"
    assert await box.execute_pending() is None
    assert box.state.ordered_depth_m == 120


async def test_flooding_valves_pumps_and_equipment():
    box, _ = make()
    inject(box.state, "flooding")
    inject(box.state, "hydraulic_leak")
    inject(box.state, "o2_generator_trip")
    box.state.tick(10)
    assert (await box.call("set_valve", {"valve": "seawater_isolation", "position": "shut", "compartment": "engine_room"}))["ok"]
    assert (await box.call("run_bilge_pump", {"compartment": "engine_room", "state": "on"}))["ok"]
    assert (await box.call("set_valve", {"valve": "hydraulic_isolation", "position": "shut"}))["ok"]
    assert (await box.call("operate_equipment", {"equipment": "o2_generator", "action": "start"}))["ok"]
    assert not (await box.call("set_valve", {"valve": "seawater_isolation", "position": "shut"}))["ok"]
    level = box.state.compartment("engine_room").water_level
    await box.call("wait_and_observe", {"seconds": 15})
    assert box.state.compartment("engine_room").water_level < level
    assert box.state.o2_generator_on and box.state.hydraulic_isolated


async def test_errors_are_returned_not_raised():
    box, _ = make()
    assert "weapons" in (await box.call("fire_torpedo", {}))["error"]
    assert "Unknown compartment" in (await box.call("read_sensors", {"compartment": "ballroom"}))["error"]
    assert "Bad arguments" in (await box.call("set_ventilation", {"compartment": "galley"}))["error"]
    assert not (await box.call("set_ventilation", {"compartment": "galley", "mode": "turbo"}))["ok"]
    assert (await box.call("wait_and_observe", {"seconds": 999}))["waited_s"] == 15
