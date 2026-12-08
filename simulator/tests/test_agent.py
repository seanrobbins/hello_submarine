import json
from types import SimpleNamespace as NS

from hello_submarine.agent.agent import SubmarineAgent, clean_reply, is_cancellation, is_confirmation, officer_name
from hello_submarine.agent.tools import ToolBox
from hello_submarine.sim import SubmarineState, inject


def tool_msg(*calls):
    return NS(content=None, tool_calls=[
        NS(id=f"call_{i}", function=NS(name=name, arguments=json.dumps(args) if isinstance(args, dict) else args))
        for i, (name, args) in enumerate(calls)
    ])


def text_msg(text):
    return NS(content=text, tool_calls=None)


class FakeLLM:
    """Stands in for AsyncOpenAI: returns scripted messages and records requests."""

    def __init__(self, *messages, error=None):
        self.messages = list(messages)
        self.requests = []
        self.error = error
        self.chat = NS(completions=NS(create=self.create))

    async def create(self, **kwargs):
        self.requests.append(kwargs)
        if self.error:
            raise self.error
        return NS(choices=[NS(message=self.messages.pop(0))])


def make(client=None):
    events = []
    box = ToolBox(SubmarineState(), emit=events.append)
    return SubmarineAgent(box, client=client, model="test-model"), box, events


async def test_llm_tool_loop_executes_tools_and_replies():
    llm = FakeLLM(
        tool_msg(("read_sensors", {"compartment": "all"})),
        tool_msg(("set_ventilation", {"compartment": "galley", "mode": "off"}),
                 ("activate_fire_suppression", {"compartment": "galley"})),
        tool_msg(("wait_and_observe", {"seconds": 10, "compartment": "galley"})),
        text_msg("<think>fire is out</think>**Fire in the galley is out.** Temperature falling."),
    )
    agent, box, events = make(llm)
    inject(box.state, "fire", "galley")
    box.state.tick(5)
    result = await agent.handle("Where is that smoke coming from?")
    assert result["mode"] == "llm"
    assert result["reply"] == "Fire in the galley is out. Temperature falling."
    assert [a["tool"] for a in result["actions"]] == ["read_sensors", "set_ventilation", "activate_fire_suppression", "wait_and_observe"]
    assert box.state.compartment("galley").fire == 0
    first = llm.requests[0]
    assert first["model"] == "test-model" and first["tools"] and first["messages"][0]["role"] == "system"
    tool_replies = [m for m in llm.requests[-1]["messages"] if m["role"] == "tool"]
    assert len(tool_replies) == 4 and tool_replies[0]["tool_call_id"] == "call_0"
    assert events[0] == {"type": "crew_message", "text": "Where is that smoke coming from?"}
    assert events[-1]["type"] == "reply"


async def test_bad_json_arguments_are_reported_to_model():
    llm = FakeLLM(tool_msg(("read_sensors", "{not json")), text_msg("Sensors unavailable."))
    agent, _, _ = make(llm)
    result = await agent.handle("status")
    tool_reply = [m for m in llm.requests[1]["messages"] if m["role"] == "tool"][0]
    assert "Could not parse" in tool_reply["content"]
    assert result["actions"] == []


async def test_round_limit_forces_a_spoken_summary():
    llm = FakeLLM(*[tool_msg(("get_ship_status", {}))] * 8, text_msg("All normal."))
    agent, _, _ = make(llm)
    result = await agent.handle("status")
    assert result["reply"] == "All normal."
    assert "tools" not in llm.requests[-1]


async def test_confirmation_flow_executes_held_order_in_code():
    llm = FakeLLM(
        tool_msg(("reactor_scram", {"reason": "coolant 352 C"})),
        text_msg("Recommend reactor SCRAM. Say confirm to execute."),
        text_msg("Reactor scrammed. Propulsion on battery."),
    )
    agent, box, _ = make(llm)
    first = await agent.handle("Coolant is through the roof, what do we do?")
    assert first["pending_confirmation"].startswith("Reactor SCRAM")
    assert box.state.scrammed is False
    second = await agent.handle("Confirm, this is Ringo")
    assert box.state.scrammed is True
    assert second["pending_confirmation"] is None
    assert second["actions"][0]["tool"] == "reactor_scram"
    assert "Ringo confirmed" in llm.requests[-1]["messages"][-1]["content"]
    assert len([m for m in llm.requests[-1]["messages"] if m["role"] == "user"]) == 2  # history kept


async def test_unnamed_confirmation_asks_who_is_confirming():
    llm = FakeLLM(
        tool_msg(("reactor_scram", {"reason": "coolant 352 C"})),
        text_msg("Recommend reactor SCRAM. Say confirm to execute."),
        text_msg("Reactor scrammed on Paul's authority."),
    )
    agent, box, events = make(llm)
    await agent.handle("Scram the reactor")
    asked = await agent.handle("Confirm")
    assert "Who is giving the confirmation?" in asked["reply"] and "John, Paul, George or Ringo" in asked["reply"]
    assert box.state.scrammed is False and asked["pending_confirmation"].startswith("Reactor SCRAM")
    assert len(llm.requests) == 2  # asked in code, not by the model
    assert any(e["type"] == "officer_name_required" for e in events)

    done = await agent.handle("Paul")
    assert box.state.scrammed is True
    assert [e for e in events if e["type"] == "confirmation_given"][0]["officer"] == "Paul"
    assert "Paul confirmed" in llm.requests[-1]["messages"][-1]["content"]


async def test_name_alone_only_confirms_straight_after_the_question():
    agent, box, _ = make()
    await agent.handle("Scram the reactor")
    await agent.handle("Make it so, this is Brian")  # not a confirming officer: asked who
    await agent.handle("What's the depth?")  # the question lapses
    r = await agent.handle("George")
    assert box.state.scrammed is False and r["pending_confirmation"] is not None
    await agent.handle("Confirm")
    r = await agent.handle("John, cancel that")  # anyone can cancel, even when asked
    assert box.state.scrammed is False and r["pending_confirmation"] is None


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


async def test_late_confirmation_does_not_execute_an_expired_order():
    llm = FakeLLM(
        tool_msg(("reactor_scram", {"reason": "coolant 352 C"})),
        text_msg("Recommend reactor SCRAM. Say confirm to execute."),
        text_msg("That order lapsed. Say it again if you still want a scram."),
    )
    agent, box, events = make(llm)
    box.clock = clock = FakeClock()
    await agent.handle("Scram the reactor")
    assert box.pending is not None
    clock.now += box.hold_timeout_s + 1
    box.expire_pending()  # as the server's ticker would, before the late confirmation arrives
    second = await agent.handle("Confirm")
    assert box.state.scrammed is False
    assert second["pending_confirmation"] is None and second["actions"] == []
    assert any(e["type"] == "confirmation_expired" for e in events)
    assert "expired" in llm.requests[-1]["messages"][-1]["content"]


async def test_fallback_reports_lapsed_and_replaced_orders():
    agent, box, _ = make()
    box.clock = clock = FakeClock()
    await agent.handle("Make depth 60 metres")
    r = await agent.handle("Scram the reactor")
    assert r["reply"].startswith("This replaces the held order: Helm: make depth 60 metres.")
    assert box.pending.tool == "reactor_scram"
    clock.now += box.hold_timeout_s + 1
    r = await agent.handle("Confirm")
    assert "lapsed" in r["reply"] and box.state.scrammed is False


async def test_llm_failure_falls_back_to_script():
    agent, box, events = make(FakeLLM(error=ConnectionError("unreachable")))
    inject(box.state, "fire", "galley")
    box.state.tick(5)
    result = await agent.handle("Where is that smoke coming from?")
    assert result["mode"] == "fallback"
    assert "galley" in result["reply"] and "out" in result["reply"]
    assert any(e["type"] == "llm_error" for e in events)


async def test_fallback_scenarios():
    agent, box, _ = make()
    assert agent.mode == "fallback"

    r = await agent.handle("Fire a torpedo at that ship")
    assert "no access to weapons" in r["reply"] and r["actions"] == []

    inject(box.state, "flooding")
    box.state.tick(10)
    r = await agent.handle("I can hear water, what's going on?")
    assert "engine room" in r["reply"] and "falling" in r["reply"]

    inject(box.state, "coolant_pump_fault")
    box.state.tick(60)
    r = await agent.handle("Check the reactor")
    assert "Standby pump started" in r["reply"]

    r = await agent.handle("Make depth 60 metres")
    assert r["pending_confirmation"] == "Helm: make depth 60 metres"
    r = await agent.handle("Belay that")
    assert r["pending_confirmation"] is None and "cancelled" in r["reply"]

    r = await agent.handle("Emergency surface now")
    assert r["pending_confirmation"].startswith("Emergency blow")
    r = await agent.handle("George here, confirm")
    assert box.state.emergency_blow_active and r["reply"].startswith("Confirmed by George.") and "executed" in r["reply"]


async def test_fallback_status_handles_active_casualty():
    agent, box, _ = make()
    r = await agent.handle("Give me a sitrep")
    assert "All systems normal" in r["reply"]
    inject(box.state, "fire", "berthing")
    box.state.tick(5)
    r = await agent.handle("What's that alarm?")
    assert "crew berthing" in r["reply"]


def test_phrase_helpers():
    confirm = ["Confirm", "Affirmative, make it so", "I don't see why not, proceed", "Execute"]
    cancel = ["Belay that", "Don't do it", "Do not confirm", "We should not proceed", "No, confirm it",
              "no", "Please don't execute that", "Cancel that order"]
    neither = ["Is there no smoke?", "What's the coolant temperature?", "I can't hear anything"]
    for text in confirm:
        assert is_confirmation(text) and not is_cancellation(text), text
    for text in cancel:
        assert is_cancellation(text) and not is_confirmation(text), text
    for text in neither:
        assert not is_confirmation(text) and not is_cancellation(text), text
    assert officer_name("confirm, this is ringo") == "Ringo" and officer_name("Ringo's confirming") == "Ringo"
    assert officer_name("Confirm, Johnny here") is None and officer_name("Confirm") is None
    assert clean_reply("- **Fire** out\n\n# done") == "Fire out done"
