"""The simulated boat: compartments, ship systems, and how they evolve over time.

Everything here is invented for demonstration. Numbers are chosen to make a
demo read well in a minute or two, not to model a real vessel.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# Bow to stern. Neighbours in this list share a bulkhead.
COMPARTMENTS = [
    "sonar_dome",
    "forward_stores",
    "control_room",
    "galley",
    "berthing",
    "reactor",
    "engine_room",
]

DISPLAY_NAMES = {
    "sonar_dome": "Sonar Dome",
    "forward_stores": "Forward Stores",
    "control_room": "Control Room",
    "galley": "Galley and Mess",
    "berthing": "Crew Berthing",
    "reactor": "Reactor Compartment",
    "engine_room": "Engine Room",
}

AMBIENT_C = {"reactor": 28.0, "engine_room": 32.0}
BASE_RADIATION = {"reactor": 0.5}

VENTILATION_MODES = ("normal", "off", "emergency_exhaust")

SUPPRESSION_SECONDS = 20.0
MAX_STEP = 1.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass
class Compartment:
    name: str
    ambient_c: float = 21.0
    temperature_c: float = 21.0
    smoke: float = 0.0  # percent obscuration
    o2: float = 20.9  # percent
    co2: float = 0.04  # percent
    water_level: float = 0.0  # percent of deck height
    radiation: float = 0.1  # microsieverts per hour
    base_radiation: float = 0.1
    fire: float = 0.0  # intensity 0-100; not directly visible to sensors
    leak_rate: float = 0.0  # percent per second at 100 m
    sea_valve_open: bool = True
    isolated: bool = False  # watertight doors shut
    ventilation: str = "normal"
    suppression_active: bool = False
    suppression_remaining: float = 0.0
    suppression_charges: int = 2
    pump_running: bool = False
    alarm: bool = False
    _fire_peak_seconds: float = field(default=0.0, repr=False)

    def sensors(self) -> dict:
        """What the fitted sensors report (no direct knowledge of `fire`)."""
        return {
            "compartment": self.name,
            "temperature_c": round(self.temperature_c, 1),
            "smoke_percent": round(self.smoke, 1),
            "flame_detector": self.fire > 3.0,
            "o2_percent": round(self.o2, 2),
            "co2_percent": round(self.co2, 2),
            "bilge_level_percent": round(self.water_level, 1),
            "radiation_usv_h": round(self.radiation, 2),
            "watertight_doors": "shut" if self.isolated else "open",
            "ventilation": self.ventilation,
            "fire_suppression": "discharging" if self.suppression_active else "standby",
            "suppression_charges_left": self.suppression_charges,
            "bilge_pump": "running" if self.pump_running else "stopped",
            "seawater_isolation_valve": "open" if self.sea_valve_open else "shut",
        }

    def snapshot(self) -> dict:
        data = self.sensors()
        data.update(
            {
                "display_name": DISPLAY_NAMES[self.name],
                "fire": round(self.fire, 1),
                "leaking": self.leak_rate > 0 and self.sea_valve_open,
                "alarm": self.alarm,
            }
        )
        return data


@dataclass
class SubmarineState:
    time_s: float = 0.0
    compartments: dict[str, Compartment] = field(default_factory=dict)

    # Navigation
    depth_m: float = 120.0
    ordered_depth_m: float = 120.0
    speed_kn: float = 8.0
    ordered_speed_kn: float = 8.0
    heading_deg: float = 45.0
    ordered_heading_deg: float = 45.0
    ballast_percent: float = 55.0
    emergency_blow_active: bool = False

    # Propulsion plant
    reactor_power: float = 60.0  # percent
    ordered_reactor_power: float = 60.0
    coolant_temp_c: float = 290.0
    coolant_pump_fault: bool = False
    standby_coolant_pump: bool = False
    scrammed: bool = False
    battery_percent: float = 98.0

    # Auxiliaries
    hydraulic_pressure_bar: float = 207.0
    hydraulic_leak: bool = False
    hydraulic_isolated: bool = False
    o2_generator_on: bool = True
    o2_generator_fault: bool = False
    co2_scrubber_on: bool = True
    general_alarm: str | None = None

    sonar_contacts: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.compartments:
            for name in COMPARTMENTS:
                ambient = AMBIENT_C.get(name, 21.0)
                rad = BASE_RADIATION.get(name, 0.1)
                self.compartments[name] = Compartment(
                    name=name,
                    ambient_c=ambient,
                    temperature_c=ambient,
                    radiation=rad,
                    base_radiation=rad,
                )

    # ------------------------------------------------------------------ helpers

    def compartment(self, name: str) -> Compartment:
        key = normalise_compartment(name)
        if key is None:
            raise KeyError(
                f"Unknown compartment '{name}'. Valid: {', '.join(COMPARTMENTS)}"
            )
        return self.compartments[key]

    def neighbours(self, name: str) -> list[Compartment]:
        index = COMPARTMENTS.index(name)
        result = []
        if index > 0:
            result.append(self.compartments[COMPARTMENTS[index - 1]])
        if index < len(COMPARTMENTS) - 1:
            result.append(self.compartments[COMPARTMENTS[index + 1]])
        return result

    @property
    def max_speed_kn(self) -> float:
        return 4.0 if self.scrammed else 25.0

    # --------------------------------------------------------------- simulation

    def tick(self, dt: float) -> list[dict]:
        """Advance the simulation by `dt` seconds. Returns notable events."""
        events: list[dict] = []
        remaining = max(0.0, dt)
        while remaining > 1e-9:
            step = min(MAX_STEP, remaining)
            self._step(step, events)
            remaining -= step
        return events

    def _step(self, dt: float, events: list[dict]) -> None:
        self.time_s += dt
        for comp in self.compartments.values():
            self._step_fire(comp, dt, events)
            self._step_water(comp, dt, events)
            self._step_atmosphere(comp, dt)
        self._step_smoke_spread(dt)
        self._step_reactor(dt, events)
        self._step_hydraulics(dt)
        self._step_navigation(dt, events)
        self._step_contacts(dt)

    def _step_fire(self, comp: Compartment, dt: float, events: list[dict]) -> None:
        if comp.suppression_active:
            comp.suppression_remaining -= dt
            if comp.suppression_remaining <= 0:
                comp.suppression_active = False
                comp.suppression_remaining = 0.0
                events.append({"type": "suppression_finished", "compartment": comp.name})

        if comp.fire > 0:
            if comp.suppression_active:
                knockdown = 10.0
                if comp.ventilation == "emergency_exhaust":
                    knockdown *= 0.4  # agent is being carried away
                elif comp.ventilation == "normal":
                    knockdown *= 0.7
                comp.fire -= knockdown * dt
            else:
                growth = 1.2 + comp.fire * 0.02
                if comp.ventilation == "emergency_exhaust":
                    growth *= 1.5
                elif comp.ventilation == "off":
                    growth *= 0.5
                if comp.o2 < 15.0:
                    growth *= 0.2
                comp.fire += growth * dt
            comp.fire = _clamp(comp.fire, 0.0, 100.0)

            if comp.fire <= 0.0:
                comp._fire_peak_seconds = 0.0
                events.append({"type": "fire_out", "compartment": comp.name})
            else:
                comp.smoke = _clamp(comp.smoke + comp.fire * 0.12 * dt, 0.0, 100.0)
                comp.o2 = _clamp(comp.o2 - comp.fire * 0.003 * dt, 5.0, 20.9)
                comp.co2 = _clamp(comp.co2 + comp.fire * 0.001 * dt, 0.04, 8.0)
                if comp.fire >= 99.0:
                    comp._fire_peak_seconds += dt
                    if comp._fire_peak_seconds >= 30.0:
                        comp._fire_peak_seconds = 0.0
                        for other in self.neighbours(comp.name):
                            if other.fire <= 0 and not (comp.isolated or other.isolated):
                                other.fire = 10.0
                                events.append(
                                    {
                                        "type": "fire_spread",
                                        "compartment": other.name,
                                        "from": comp.name,
                                    }
                                )

        target = comp.ambient_c + comp.fire * 5.0
        if target > comp.temperature_c:
            rate = 0.15
        else:
            rate = 0.10 if comp.suppression_active else 0.04
        comp.temperature_c += (target - comp.temperature_c) * min(1.0, rate * dt)

    def _step_water(self, comp: Compartment, dt: float, events: list[dict]) -> None:
        before = comp.water_level
        if comp.leak_rate > 0 and comp.sea_valve_open:
            comp.water_level += comp.leak_rate * max(0.2, self.depth_m / 100.0) * dt
        if comp.pump_running:
            comp.water_level -= 1.0 * dt
        comp.water_level = _clamp(comp.water_level, 0.0, 100.0)
        if before > 0 and comp.water_level <= 0:
            events.append({"type": "compartment_dry", "compartment": comp.name})

    def _step_atmosphere(self, comp: Compartment, dt: float) -> None:
        if comp.ventilation == "normal":
            comp.smoke -= 0.4 * dt
        elif comp.ventilation == "emergency_exhaust":
            comp.smoke -= 4.0 * dt
        comp.smoke = _clamp(comp.smoke, 0.0, 100.0)

        if comp.fire <= 0 and comp.ventilation != "off":
            target_o2 = 20.9 if self.o2_generator_on else 0.0
            if self.o2_generator_on:
                comp.o2 += (target_o2 - comp.o2) * min(1.0, 0.03 * dt)
            target_co2 = 0.04
            if self.co2_scrubber_on:
                comp.co2 += (target_co2 - comp.co2) * min(1.0, 0.03 * dt)
        if not self.o2_generator_on:
            comp.o2 = _clamp(comp.o2 - 0.02 * dt, 5.0, 20.9)
        if not self.co2_scrubber_on:
            comp.co2 = _clamp(comp.co2 + 0.01 * dt, 0.04, 8.0)

        target_rad = comp.base_radiation
        if comp.name == "reactor" and self.coolant_temp_c > 345.0:
            target_rad += (self.coolant_temp_c - 345.0) * 0.8
        comp.radiation += (target_rad - comp.radiation) * min(1.0, 0.1 * dt)

    def _step_smoke_spread(self, dt: float) -> None:
        for index in range(len(COMPARTMENTS) - 1):
            a = self.compartments[COMPARTMENTS[index]]
            b = self.compartments[COMPARTMENTS[index + 1]]
            if a.isolated or b.isolated:
                continue
            flow = (a.smoke - b.smoke) * 0.03 * dt
            a.smoke = _clamp(a.smoke - flow, 0.0, 100.0)
            b.smoke = _clamp(b.smoke + flow, 0.0, 100.0)

    def _step_reactor(self, dt: float, events: list[dict]) -> None:
        target_power = 0.0 if self.scrammed else self.ordered_reactor_power
        rate = 25.0 if self.scrammed else 2.0
        diff = target_power - self.reactor_power
        self.reactor_power += _clamp(diff, -rate * dt, rate * dt)

        target_temp = 250.0 + self.reactor_power * 0.67
        if self.scrammed:
            target_temp = 180.0
        if self.coolant_pump_fault and not self.standby_coolant_pump:
            target_temp += 70.0
        self.coolant_temp_c += (target_temp - self.coolant_temp_c) * min(1.0, 0.03 * dt)

        if self.scrammed:
            self.battery_percent = _clamp(self.battery_percent - 0.03 * dt, 0.0, 100.0)
        else:
            self.battery_percent = _clamp(self.battery_percent + 0.02 * dt, 0.0, 100.0)

    def _step_hydraulics(self, dt: float) -> None:
        if self.hydraulic_leak and not self.hydraulic_isolated:
            self.hydraulic_pressure_bar -= 1.5 * dt
        else:
            target = 180.0 if self.hydraulic_leak else 207.0
            self.hydraulic_pressure_bar += (target - self.hydraulic_pressure_bar) * min(
                1.0, 0.05 * dt
            )
        self.hydraulic_pressure_bar = _clamp(self.hydraulic_pressure_bar, 0.0, 207.0)

    def _step_navigation(self, dt: float, events: list[dict]) -> None:
        if self.emergency_blow_active:
            self.ballast_percent = _clamp(self.ballast_percent - 8.0 * dt, 0.0, 100.0)
            self.ordered_depth_m = 0.0
            self.depth_m = _clamp(self.depth_m - 4.0 * dt, 0.0, 600.0)
            if self.depth_m <= 0.0:
                self.emergency_blow_active = False
                events.append({"type": "surfaced"})
        else:
            plane_rate = 1.5 if self.hydraulic_pressure_bar >= 120.0 else 0.5
            plane_rate *= max(0.2, min(1.0, self.speed_kn / 6.0))
            diff = self.ordered_depth_m - self.depth_m
            self.depth_m += _clamp(diff, -plane_rate * dt, plane_rate * dt)

        ordered_speed = min(self.ordered_speed_kn, self.max_speed_kn)
        diff = ordered_speed - self.speed_kn
        self.speed_kn += _clamp(diff, -0.5 * dt, 0.5 * dt)

        turn = (self.ordered_heading_deg - self.heading_deg + 540.0) % 360.0 - 180.0
        self.heading_deg = (self.heading_deg + _clamp(turn, -3.0 * dt, 3.0 * dt)) % 360.0

    def _step_contacts(self, dt: float) -> None:
        for contact in self.sonar_contacts:
            contact["range_m"] = max(
                200.0, contact["range_m"] - contact.get("closing_mps", 0.0) * dt
            )

    # ------------------------------------------------------------------ reports

    def alerts(self) -> list[dict]:
        found: list[dict] = []

        def add(code: str, severity: str, message: str, compartment: str | None = None):
            found.append(
                {
                    "code": code,
                    "severity": severity,
                    "compartment": compartment,
                    "message": message,
                }
            )

        for comp in self.compartments.values():
            label = DISPLAY_NAMES[comp.name]
            if comp.fire > 3.0:
                add("flame_detected", "critical", f"Flame detector tripped in {label}", comp.name)
            if comp.smoke > 5.0:
                add("smoke", "warning", f"Smoke detected in {label} ({comp.smoke:.0f}%)", comp.name)
            if comp.temperature_c > 60.0:
                add(
                    "high_temperature",
                    "critical" if comp.temperature_c > 150 else "warning",
                    f"High temperature in {label} ({comp.temperature_c:.0f} C)",
                    comp.name,
                )
            if comp.water_level > 5.0:
                add(
                    "flooding",
                    "critical" if comp.water_level > 40 else "warning",
                    f"High bilge level in {label} ({comp.water_level:.0f}%)",
                    comp.name,
                )
            if comp.o2 < 19.0:
                add("low_oxygen", "warning", f"Low oxygen in {label} ({comp.o2:.1f}%)", comp.name)
            if comp.co2 > 1.0:
                add("high_co2", "warning", f"High CO2 in {label} ({comp.co2:.1f}%)", comp.name)
            if comp.radiation > 5.0:
                add(
                    "radiation",
                    "critical",
                    f"Elevated radiation in {label} ({comp.radiation:.0f} uSv/h)",
                    comp.name,
                )

        if self.coolant_temp_c > 320.0:
            add(
                "coolant_high",
                "critical" if self.coolant_temp_c > 340 else "warning",
                f"Reactor coolant temperature high ({self.coolant_temp_c:.0f} C)",
                "reactor",
            )
        if self.hydraulic_pressure_bar < 150.0:
            add(
                "hydraulics_low",
                "warning",
                f"Hydraulic pressure low ({self.hydraulic_pressure_bar:.0f} bar)",
                "engine_room",
            )
        if not self.o2_generator_on:
            add("o2_generator_off", "warning", "Oxygen generator is off line", "engine_room")
        if not self.co2_scrubber_on:
            add("co2_scrubber_off", "warning", "CO2 scrubber is off line", "engine_room")
        if self.battery_percent < 20.0:
            add("battery_low", "warning", f"Battery low ({self.battery_percent:.0f}%)")
        for contact in self.sonar_contacts:
            add(
                "sonar_contact",
                "info",
                f"Sonar contact {contact['id']}: {contact['classification']}, "
                f"bearing {contact['bearing_deg']:03.0f}, range {contact['range_m']:.0f} m",
                "sonar_dome",
            )
        return found

    def ship_status(self) -> dict:
        return {
            "time_s": round(self.time_s, 1),
            "depth_m": round(self.depth_m, 1),
            "ordered_depth_m": round(self.ordered_depth_m, 1),
            "speed_kn": round(self.speed_kn, 1),
            "ordered_speed_kn": round(self.ordered_speed_kn, 1),
            "heading_deg": round(self.heading_deg, 0),
            "ordered_heading_deg": round(self.ordered_heading_deg, 0),
            "ballast_percent": round(self.ballast_percent, 0),
            "emergency_blow_active": self.emergency_blow_active,
            "reactor_power_percent": round(self.reactor_power, 1),
            "reactor_scrammed": self.scrammed,
            "coolant_temp_c": round(self.coolant_temp_c, 1),
            "main_coolant_pump": "FAULT" if self.coolant_pump_fault else "running",
            "standby_coolant_pump": "running" if self.standby_coolant_pump else "stopped",
            "battery_percent": round(self.battery_percent, 1),
            "hydraulic_pressure_bar": round(self.hydraulic_pressure_bar, 0),
            "hydraulic_leak_isolated": self.hydraulic_isolated,
            "o2_generator": "running" if self.o2_generator_on else "off",
            "co2_scrubber": "running" if self.co2_scrubber_on else "off",
            "general_alarm": self.general_alarm,
            "sonar_contacts": [dict(c) for c in self.sonar_contacts],
        }

    def snapshot(self) -> dict:
        """Full JSON-serialisable state for the display."""
        return {
            "ship": self.ship_status(),
            "compartments": {
                name: comp.snapshot() for name, comp in self.compartments.items()
            },
            "alerts": self.alerts(),
        }


def normalise_compartment(name: str) -> str | None:
    """Map loose names ('Engine Room', 'the galley', 'mess') to a compartment key."""
    if not name:
        return None
    key = name.strip().lower().replace("-", " ").replace("_", " ")
    if key.startswith("the "):
        key = key[4:]
    aliases = {
        "sonar": "sonar_dome",
        "sonar dome": "sonar_dome",
        "sonar room": "sonar_dome",
        "bow": "sonar_dome",
        "forward stores": "forward_stores",
        "stores": "forward_stores",
        "storeroom": "forward_stores",
        "control": "control_room",
        "control room": "control_room",
        "conn": "control_room",
        "bridge": "control_room",
        "galley": "galley",
        "mess": "galley",
        "galley and mess": "galley",
        "kitchen": "galley",
        "berthing": "berthing",
        "crew berthing": "berthing",
        "bunks": "berthing",
        "crew quarters": "berthing",
        "reactor": "reactor",
        "reactor compartment": "reactor",
        "reactor room": "reactor",
        "engine room": "engine_room",
        "engineering": "engine_room",
        "engine": "engine_room",
        "machinery": "engine_room",
        "aft": "engine_room",
    }
    if key in aliases:
        return aliases[key]
    underscored = key.replace(" ", "_")
    return underscored if underscored in COMPARTMENTS else None
