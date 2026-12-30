# Design

This document tells how House Fingerprint works and why. Read it before you change the method. Keep it up to date.

## Goal

Answer three questions with data that a home already records:

1. Which room sets the flow temperature of the heating, and what flow temperature does the house need on the coldest day?
2. What does each room get if the heating runs at a lower flow temperature, for example with a heat pump?
3. What did a renovation change, for example new windows?

The "before" data for question 3 can be recorded only before the work starts. Thus the integration must be useful with few sensors, and it must work from day one.

## Not goals

- It does not control the heating. It only reads.
- It does not calculate money. An energy integration can do that.
- It does not replace a room-by-room heat load calculation by a professional.

## What was tested first

The method was selected with one winter of hourly data from a real house (1970, radiators, heating curve, no gas meter in Home Assistant).

| Idea                                         | Result                                                                          | Decision                     |
| -------------------------------------------- | ------------------------------------------------------------------------------- | ---------------------------- |
| Speed of cooling when the heating is off     | Nights differ by about 80 %. It also needs a heat-demand signal for each room.  | Rejected                     |
| Room temperature against outdoor temperature | The room temperature hardly changes, because the heating curve corrects for it. | Rejected                     |
| Night heat balance of room and radiator      | Nights differ by 5 % in rooms with open valves.                                 | Used for rooms               |
| Heat used against outdoor temperature        | Standard method (energy signature). Needs a heat or gas meter.                  | Used for the house, optional |

## Method: rooms

Over a day, the heat from the radiator equals the heat that the room loses:

```
K · (water − indoor)^1.3 = H · (indoor − outdoor − free)
```

`K` is the size of the radiator and `H` is the heat loss of the room. Neither is known, but their ratio is measured each night:

```
ratio = (indoor − outdoor − free) / (water − indoor)^1.3
```

`free` is the heat from people, devices and sun that the walls stored. It is set to 2 K. Regressions on the real house gave 0 to 5 K, different for each room, so one fixed value and a wider error are more honest than a fitted one.

A high ratio is good: the radiator is large for what the room loses.

**Input for one night.** Hourly means from long-term statistics, which Home Assistant keeps forever. The room is measured from 00:00 to 06:00, without sun and with few disturbances. The water and the outdoor temperature are means of the 24 hours that end at 06:00, because the walls store the heat of the day. An earlier version used only the 6 hours. With a night setback of 5 K, it then needed 4.5 K too little water, and the end of the setback looked like a change of the heat loss in 9 of 10 simulated rooms.

- `indoor`: mean of the room thermometer in the 6 hours.
- `outdoor`: mean of the coldest outdoor thermometer in each hour, because the sun warms a sensor and never cools it. An hour counts only if all of them have data. Otherwise, a sensor that is added or removed looks like another climate.
- `water`: the mean of flow and return, as the steady temperature that gives the same heat as the changing one. Up to 4 hours in which the flow is 8 K above its usual value do not count: the boiler heats the hot water tank. That finds long charges. A charge of 15 minutes adds only about 5 K to the mean of the hour, so if a sensor counts the energy for hot water, all hours with hot water are left out, as long as 8 others remain. The radiators get nothing during a charge, so the output of the day is made smaller by the time it took. This time is the part of hot water in the energy of the burner in that hour. In a simulation with a charge every 3 hours, the ratio was more than 8 % too low without this, and is right to 2 % with it. There are three sources, the best one first:
  - `both`: flow and return sensors,
  - `flow`: a flow sensor minus half of a usual 5 K spread,
  - `curve`: the heating curve, the spread and the night reduction that were read at the controller. The first day of a curve does not count, because the hour of the change is not known.

**A night counts only if:**

- at least 5 of the 6 hours and 20 of the 24 hours have data,
- the room temperature moves by 0.7 K or less, so that the balance is steady,
- the room is at least 8 K warmer than outside, so that free heat is a small part,
- the water is at least 6 K warmer than the room, so that the heating is on,
- the valve demand is at least 80 %, if the room has a demand sensor. A closed valve would look like a small radiator.

**From a curve to sensors.** With new sensors, the fit from the curve stays until 10 nights have the better source. The advice for the next setting uses the nights of both, because it needs only the room temperature and not the water.

**Result.** The median ratio of the nights that have the same source. The error is the 95 % error of the median. One night is similar to the next (a correlation of at least 0.3 is assumed), so 60 nights are worth about 30 or less. For few nights, Student's t makes the error larger. At least 10 nights are necessary.

**Needed flow temperature.** Solve the balance for the water at the target room temperature and the design outdoor temperature. The house needs the highest value of all rooms that count for it. A room with floor heating or one that is kept cool can be left out. That room is the limiting room. A room that has no new nights after a change still counts with its old value: water that is too cold for one room is worse than an answer that is too careful.

**The next setting of the heating curve.** The needed flow temperature is a calculation for a day that is far colder than the measured ones, and its error is 5 to 12 K. As a setting to try, it can be far too low or too high. So the advice does not use it. It starts from the mean temperature of each room in the last 3 good nights with the present setting, and calculates only the difference that a cooler curve makes in the coldest of these nights. One step is 3 K or less. No measured room may get more than 1 K colder than wanted. If one already is, the advice is a warmer curve. Above 7 °C outside, there is no advice, because then every curve is warm enough. `tests/test_advice.py` follows the advice through simulated winters.

**Extrapolation.** The design temperature is mostly far below the coldest night on record. In the test data the ratio changes by up to 1.5 % for each K outside. Thus the error of the needed flow temperature gets 1 % of the ratio for each K between the coldest night and the design temperature. The interface always shows the coldest night.

**Water error.** The mean water temperature can be wrong by 0.5 K (`both`), 2 K (`flow`, the spread is unknown) or 4 K (`curve`: the entry, the shape of the curve, a boiler that averages its outdoor sensor, the spread). This is part of the error of the needed flow temperature. With all these faults in a simulation, the true flow temperature was inside the error in 96 % of the rooms.

**A valve that holds back.** If the curve is lowered and the valve is open, the room gets cooler. If the room stays as it was, its valve has opened further, or the water did not follow the curve. Both make the radiator look too small. So if the nights of two curves that are at least 4 K apart differ by more than 12 % in their ratio, the result is shown as "at most". In a simulation, the difference was −3 to 11 % with open valves and about 20 % with throttled ones. From February to April, the sun in the walls gives the same picture, so these nights are left out. The result is also "at most" if the demand sensor shows that the valve closes on most days.

## Method: before and after

A change has a name, a first day and a last day. Nights during the work do not count. The changes split the time into phases, and each phase gets its own fit.

Rules for a fair comparison:

- **Same weather.** Only nights in the outdoor range that both phases share are compared. Without this rule, a mild "before" and a cold "after" give a false change of up to 10 %.
- **New heating or another source.** With the same source and the same heating, the water error is the same before and after, and cancels. A heat pump changes the water flow and the spread, and it has its own curve. Then the water errors of both sides are added to the error. The same applies if a curve is compared with a sensor. A change stores if the heating is new.
- **An old curve ends with a new heating.** A curve from before a heat pump says nothing about its water. Without a new curve or a sensor, the nights after it do not count.
- **Short phases are bridged.** Two changes in the same spring leave few and mild nights between them. If a phase cannot be compared with the one before it, it is compared with an earlier one, and the result shows all changes between them together.
- **No claim without proof.** A change is "clear" only if it is larger than the 95 % error of the difference.

**Free heat and cooler water.** After a heat pump is installed, the water is cooler and the radiators give less. Then free heat has a larger share, and a house that did not change looks up to 10 % better. A simulation showed this. Correcting for 2 K of free heat removes a part. For the rest, and for neighbour rooms and habits that change, the error gets 5 % plus a quarter of the difference in radiator output between the phases. `tests/test_changes.py` covers a new spread, wrong curves and a change of the source. A setback or a curve that changes and is not entered still looks like a change of the house.

The result is the change of the heat loss, `before / after − 1`. This is correct only if the radiator and its valve are the same. A thermostatic valve throttles, so its removal looks like a larger radiator. A change stores which rooms get a new radiator, or had a valve that was often closed. For them, only the needed flow temperature is compared.

## Method: house

With a heat meter, a gas meter or manual gas readings, a line through heat power against outdoor temperature gives:

- the slope: the heat loss of the whole house in W/K,
- the value at the design temperature: the heat load in kW, with hot water included. Its error covers only the scatter of the periods, not the heat from 1 m³ of gas.

**Before and after.** The slope is a weak proof: with 20 weekly readings before and 26 after, its error was ±28 % in a simulation. So the comparison uses the heat at the same outdoor temperature. Three steps make it fair:

1. The heat for hot water is subtracted. It is what the meter shows in warm periods, or 0.4 kW. Both phases use the same, lower value: in a cool spring, the warm weeks still have some heating in them.
2. The rest is converted to rooms with 20 °C, with the mean of the rooms that were measured in all periods of both phases. Without this, rooms that are 1 K warmer look like 7 % more heat loss.
3. Each phase gets a line. The two lines are compared at the mean outdoor temperature of the weather that both phases share.

The error gets 3 % for sun and habits. In simulated houses, a change of 10 % was found in 97 % of the runs, and an unchanged house gave a clear result in 0 % of them, or in 3 % with only 8 weeks before the change. The heat falls a little more than the W/K, because free heat stays the same: 20 % less heat loss gives about 23 % less heat. The result is thus called heat, not heat loss.

Radiators and valves have no influence on this.

A meter sensor gives one point for 7 days in a row. The walls follow the weather days later, so single days make the slope 7 % too small. A day counts only if the meter also has data on the day before and after it, because Home Assistant puts all the heat of a gap on one day. If there is more than one meter, all meters that the phase has must be there. Manual readings give one point between two readings, weighted by its length. Only periods below 14 °C count, and at most 10 % of the days of a period may be warmer. A gap between two readings that has a summer in it does not count. A fit needs 6 periods, and 5 K between the coldest and the mildest.

Gas in m³ is multiplied by the heat that the boiler delivers per m³ (default 9.5 kWh). An error in this factor scales the W/K, but not a before/after change with the same boiler and the same control. Hot bursts condense less than a steady curve, so a new control must be entered as new heating. If the heat source changes, 15 % is added to the error, because the real value is between about 8.3 and 11 kWh. After a change from gas to a heat pump, the heat meter of the heat pump must be a heat output meter, not an electricity meter.

## Method: boiler

A boiler has no gas meter. A gateway calculates the energy from the modulation of the burner and the nominal power, so it is only as right as that number, and it is the energy of the gas, not the heat. Thus it is never used as a heat meter. The first and the last gas meter reading in the time in which it was counted give the m³ for each kWh. The error is 1 m³ of the difference, because most people read whole m³. At least 3 days and 20 m³ are necessary.

A calibrated boiler gives weeks for the line of the house, with the same factor for the heat from 1 m³. Manual readings fill the time before the boiler was counted. Both measure the same gas, so they can share one line.

**Efficiency.** It cannot be measured without a heat meter. The estimate is the part of the gross calorific value that a condensing boiler gives to the water at a return temperature: 97.5 % at 30 °C, 94.3 % at 40 °C, 90.7 % at 50 °C and 88 % from 57 °C, where nothing condenses. Hot water counts with 88 %. The error is set to 4 %. It is only shown, and changes no other result.

**Heat pump.** The output of a heat pump falls with the outdoor temperature, by about 2 % of its output at −7 °C for each K. Where this line meets that of the house, the heat pump needs help. The heat of the house includes hot water.

## Architecture

```
recorder statistics ─┐
settings ────────────┼─> coordinator.py ─> core.py ─> result ─> sensors
manual readings ─────┘                                      └─> get_results action ─> card, scripts, agents
```

- `core.py`: the method. Plain Python, no Home Assistant import, no numpy.
- `coordinator.py`: reads the statistics and the readings, calls the core. Runs once a day at 07:00 and after each change of the settings.
- `config_flow.py`: the main settings, and subentries for rooms, heating curves and changes.
- `sensor.py`: needed flow temperature of the house and of each room, limiting room, heat loss, heat load.
- `advice.py`: the report in words: the next step for the heating curve, what a person has to do, and the summary.
- `services.py`: `get_results`, `add_meter_reading`, `remove_meter_reading`.
- `reminder.py`: if turned on, a weekly notification to the phone app. A reply goes through `add_meter_reading`, so the same checks apply. The time of the last question is stored, so that a start after the planned time can ask late.
- `frontend/house-fingerprint-card.js`: one card, no build step.

A sensor can be replaced: the settings take several flow, return and room sensors, and a later one counts in the hours that both have. So the time before a heat pump is not lost.

Results are never stored. They are always calculated again from the statistics, so a better method also improves old results. Only the manual readings are stored. A repair issue names sensors that gave no statistics for 3 days, for example after a rename.

## Proof

- `tests/test_core.py` simulates houses with known heat loss, free heat, noise and weather, and checks that the method finds the known values.
- The method was run on the real house before release. Fitted on the mild nights, it predicted the room temperature of the cold nights with a mean error of 0.2 to 0.7 K. It found the same flow temperature as a manual test of the heating curve.

## Known limits

- A fixed value for free heat is only roughly right for a room with much sun or many people.
- A night setback in a heating curve must be entered. From a set room temperature, its size in K of water is only a guess.
- Works in the same warm season get one result together.
- A gas meter that was replaced starts at a lower number. Such a reading is refused.
- A valve that throttles looks like a small radiator. The demand sensor of a valve does not always show it, and the check above needs two heating curves.
- Heat from neighbour rooms counts as heat from the radiator.
- Wind is not used.
- A calculated flow temperature is only as good as the curve that was entered.
