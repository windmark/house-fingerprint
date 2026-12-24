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

On a calm night without sun, the heat from the radiator equals the heat that the room loses:

```
K · (water − indoor)^1.3 = H · (indoor − outdoor − free)
```

`K` is the size of the radiator and `H` is the heat loss of the room. Neither is known, but their ratio is measured each night:

```
ratio = (indoor − outdoor − free) / (water − indoor)^1.3
```

`free` is the heat from people, devices and sun that the walls stored. It is set to 2 K. Regressions on the real house gave 0 to 5 K, different for each room, so one fixed value and a wider error are more honest than a fitted one.

A high ratio is good: the radiator is large for what the room loses.

**Input for one night.** Hourly means from 00:00 to 06:00, from long-term statistics, which Home Assistant keeps forever.

- `indoor`: mean of the room thermometer.
- `outdoor`: mean of the coldest outdoor thermometer in each hour, because the sun warms a sensor and never cools it. An hour counts only if all of them have data. Otherwise, a sensor that is added or removed looks like another climate.
- `water`: the mean of flow and return. There are three sources, the best one first:
  - `both`: flow and return sensors,
  - `flow`: a flow sensor minus half of a usual 5 K spread,
  - `curve`: the heating curve and the spread that were read at the controller.

**A night counts only if:**

- at least 5 of the 6 hours have data,
- the room temperature moves by 0.7 K or less, so that the balance is steady,
- the room is at least 8 K warmer than outside, so that free heat is a small part,
- the water is at least 6 K warmer than the room, so that the heating is on,
- the valve demand is at least 80 %, if the room has a demand sensor. A closed valve would look like a small radiator.

**Result.** The median ratio of the nights that have the same source. The error is the 95 % error of the median. One night is similar to the next (a correlation of at least 0.3 is assumed), so 60 nights are worth about 30 or less. For few nights, Student's t makes the error larger. At least 10 nights are necessary.

**Needed flow temperature.** Solve the balance for the water at the target room temperature and the design outdoor temperature. The house needs the highest value of all rooms. That room is the limiting room. A room that has no new nights after a change still counts with its old value: water that is too cold for one room is worse than an answer that is too careful.

**Extrapolation.** The design temperature is mostly far below the coldest night on record. In the test data the ratio changes by up to 1.5 % for each K outside. Thus the error of the needed flow temperature gets 1 % of the ratio for each K between the coldest night and the design temperature. The interface always shows the coldest night.

**Water error.** The mean water temperature can be wrong by 0.5 K (`both`), 2 K (`flow`, the spread is unknown) or 2.5 K (`curve`, the entry and the model of the curve). This is part of the error of the needed flow temperature.

## Method: before and after

A change has a name, a first day and a last day. Nights during the work do not count. The changes split the time into phases, and each phase gets its own fit.

Rules for a fair comparison:

- **Same weather.** Only nights in the outdoor range that both phases share are compared. Without this rule, a mild "before" and a cold "after" give a false change of up to 10 %.
- **New heating or another source.** With the same source and the same heating, the water error is the same before and after, and cancels. A heat pump changes the water flow and the spread, and it has its own curve. Then the water errors of both sides are added to the error. The same applies if a curve is compared with a sensor. A change stores if the heating is new.
- **Short phases are bridged.** Two changes in the same spring leave few and mild nights between them. If a phase cannot be compared with the one before it, it is compared with an earlier one, and the result shows all changes between them together.
- **No claim without proof.** A change is "clear" only if it is larger than the 95 % error of the difference.

**Free heat and cooler water.** After a heat pump is installed, the water is cooler and the radiators give less. Then free heat has a larger share, and a house that did not change looks up to 10 % better. A simulation showed this. Correcting for 2 K of free heat removes a part. For the rest, the error gets 2 % plus a quarter of the difference in radiator output between the phases. With this, the true value was inside the error in 98 % of 216 simulated before/after pairs. These pairs cover free heat and cooler water only. `tests/test_changes.py` covers a new spread, wrong curves and a change of the source.

The result is the change of the heat loss, `before / after − 1`. This is correct only if the radiator and its valve are the same. A thermostatic valve throttles, so its removal looks like a larger radiator. A change stores which rooms get a new radiator or lose their valve. For them, only the needed flow temperature is compared.

## Method: house

With a heat meter, a gas meter or manual gas readings, a line through heat power against outdoor temperature gives:

- the slope: the heat loss of the whole house in W/K,
- the value at the design temperature: the heat load in kW, with hot water included.

Radiators have no influence on this. It is the best proof for windows and insulation.

A meter sensor gives one point per day. A day counts only if the meter also has data on the day before and after it, because Home Assistant puts all the heat of a gap on one day. If there is more than one meter, all meters that the phase has must be there. Manual readings give one point between two readings, weighted by its length. Only periods below 14 °C count, and at most 10 % of the days of a period may be warmer. A gap between two readings that has a summer in it does not count. A fit needs 10 days or 6 reading periods, and 5 K between the coldest and the mildest.

Gas in m³ is multiplied by the heat that the boiler delivers per m³ (default 9.5 kWh). An error in this factor scales the W/K, but not a before/after change with the same boiler. If the heat source changes, 15 % is added to the error, because the real value is between about 8.3 and 11 kWh. After a change from gas to a heat pump, the heat meter of the heat pump must be a heat output meter, not an electricity meter.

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
- `services.py`: `get_results`, `add_meter_reading`, `remove_meter_reading`.
- `reminder.py`: if turned on, a weekly notification to the phone app. A reply goes through `add_meter_reading`, so the same checks apply.
- `frontend/house-fingerprint-card.js`: one card, no build step.

Results are never stored. They are always calculated again from the statistics, so a better method also improves old results. Only the manual readings are stored. A repair issue names sensors that gave no statistics for 3 days, for example after a rename.

## Proof

- `tests/test_core.py` simulates houses with known heat loss, free heat, noise and weather, and checks that the method finds the known values.
- The method was run on the real house before release. Fitted on the mild nights, it predicted the room temperature of the cold nights with a mean error of 0.2 to 0.7 K. It found the same flow temperature as a manual test of the heating curve.

## Known limits

- A fixed value for free heat is only roughly right for a room with much sun or many people.
- A heating curve that is lower at night must be entered with its night value.
- A valve without a demand sensor that throttles in all nights looks like a small radiator.
- Heat from neighbour rooms counts as heat from the radiator.
- Wind is not used.
- A calculated flow temperature is only as good as the curve that was entered.
