# ATM-01: Atmosphere control
Keywords: oxygen, o2, co2, carbon dioxide, air, breathe, breathing, atmosphere, generator, scrubber, stuffy, headache

The boat makes its own oxygen by electrolysis and removes CO2 with scrubbers. Limits: oxygen 19.0 to 21.5 percent, CO2 below 0.5 percent normal, above 1.0 percent requires action.

1. ASSESS. Read sensors for all compartments and get ship status for the oxygen generator and CO2 scrubber.
2. RESTART. If the oxygen generator has tripped, restart it (operate_equipment o2_generator start). If the scrubber is off, start it.
3. SUPPLEMENT. If oxygen is below 19 percent and the generator cannot be restored, light oxygen candles (operate_equipment oxygen_candles light). Each set of candles raises oxygen by about one percent across the boat.
4. VERIFY. Wait 10 seconds and re-read oxygen levels.
5. ANNOUNCE. If oxygen falls below 18 percent, announce: "Low oxygen. Crew not on watch to their bunks, minimise activity."
