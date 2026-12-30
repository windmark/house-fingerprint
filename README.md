# House Fingerprint

> **Disclaimer:** This project is vibe coded and just for fun.

A Home Assistant integration that measures how much heating each room needs, and what a renovation really changed.

<img src="docs/images/card.png" width="390" alt="The card: needed flow temperature, each room at a chosen flow temperature, and the effect of new windows">

It answers three questions from data that you already record:

- **Which room sets my flow temperature?** And what does the house need on the coldest day?
- **What happens with cooler water?** Move the slider and see the temperature that each room gets.
- **What did the new windows change?** Compare the nights before and after, in the same weather.

> [!IMPORTANT]
> The "before" can be recorded only before the work starts. If you plan a renovation, set this up now.

## What you need

- Home Assistant 2026.9 or newer.
- A thermometer in each room, and one or more outside.
- The flow temperature of the heating, from a sensor or from the heating curve that is set at your controller. A return temperature sensor makes the result better.
- Radiators. Floor heating is slower and follows another formula, so its results are not reliable.

Optional:

- The demand of each valve in %. Nights with a closed valve then do not count.
- The energy that your boiler counts, for example from [EMS-ESP](https://emsesp.org). It takes the place of a gas meter sensor.
- A meter for heat or gas. Without a meter sensor, type in your gas meter about once a week.

## Install

[![Open your Home Assistant instance and open the repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=windmark&repository=house-fingerprint&category=integration)

Or in HACS, add `https://github.com/windmark/house-fingerprint` as a custom repository of the type Integration.

Download **House Fingerprint** and restart Home Assistant.

### Setup

[![Open your Home Assistant instance and start setting up House Fingerprint.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=house_fingerprint)

Or go to **Settings → Devices & services → Add integration** and select **House Fingerprint**.

1. **Your rooms.** The best thermometer of each area is already selected, and the outdoor ones are recognized. Clear the rooms that you do not heat.
2. **Your heating water.** Enter the heating curve that is set at your controller, or select a flow temperature sensor. Past nights then count too.

Enter the temperature that you want in your rooms. Each room can have its own in its settings, and a room that is usually warmer, like a bathroom, gets one at the setup. A heating demand sensor of the room is found too.

Did you change the heating curve before? Add the older settings with **Add heating curve**, with the day you set each one.

Then add the card **House Fingerprint** to a dashboard.

## Use

### Rooms

A room needs 10 good nights. A night is good if it is cold, the heating is on and the room temperature is steady.

The card says "at most" if a valve seems to hold a room back. The room then needs cooler water than the number tells.

**Rooms** on the card shows the water temperature that each room needs, on one scale. Move the slider: a red room would be too cold on the coldest day. Tap a room to see its details, also how much stronger its radiator must be.

Check the temperature that you want in each room. For a room with floor heating, or one that you keep cool on purpose, switch off **Counts for the house** in its settings.

Open the valves of the rooms that you want to measure. A closed valve looks like a small radiator.

### Try cooler water

The card suggests the next setting of the heating curve. It is a small step of 1 to 3 °C, and only if no measured room should get more than 1 °C colder than you want in weather like now. It starts from what your rooms have at night, not from the calculated flow temperature.

After 3 good nights with the new setting, the card says if it can go further, or if a room got too cold. If you enter a **Flow temperature you aim for**, for example the one of a planned heat pump, the advice stops there.

You change the heating curve yourself. Do it only in weeks in which you can watch the rooms, and go back in frost if a room gets too cold.

### What to do next, and a summary

The card lists what only you can do: a valve to open, a gas reading, a curve to enter, or what is missing before a planned change.

**Summary to send or keep** at the end of the card has all results as text, for an installer or as a record of the time before the work.

### Boiler

A gateway like [EMS-ESP](https://emsesp.org) shows what a boiler does. Select these sensors in the settings:

- **Flow and return temperature.** They take the place of the heating curve after 10 good nights. Until then, the curve still counts.
- **Energy of the burner**, `nrgtotal` in EMS-ESP. A boiler does not measure its gas. It calculates it from its power, and that can be wrong by 10 % or more. So read the gas meter when you add the sensor, and again a week later. From then on, the energy is corrected, and one reading a month is enough. If you change the nominal power in EMS-ESP later, the correction is wrong.
- **Energy for hot water**, `dhw nrg` in EMS-ESP. While the boiler heats the tank, the radiators get nothing. These hours then do not count as heating water.
- **Setting of the heating curve**, `hc1 designtemp` in EMS-ESP. A new setting is noted for you each morning.

The card then shows the gas for each day, the part for hot water, and the efficiency. The efficiency is an estimate from the return temperature, for a condensing boiler.

### Heat pump

Enter the output of the heat pump you plan, at −7 °C outside and at the flow temperature you need. The card shows how cold it can get before the heat pump needs help, and what is missing on the coldest day. It uses the house as it was measured, before any work that is still planned.

### Changes

Select **Add change** for work such as new windows, insulation or a heat pump. Set the first and the last day. If a room gets a new radiator, or loses a valve that was often closed, select it there. For a heat pump, a new controller, a new pump or a hydraulic balancing, switch on **New heat source, pump or water flow**.

After the work, the card compares nights with the same outdoor temperature. It says "Cannot tell yet" if the difference is smaller than the error. ± means that the true value is inside this range with 95 % certainty.

So that the result is right:

- Leave all thermometers where they are.
- Keep the valves open, before and after. A valve that closes further hides better windows.
- Enter each new setting of the heating curve, also a new night setback. A lower curve that is not entered looks like worse windows.
- Works in the same warm season get one result together. To see them apart, you need cold weeks between them.

**Do you plan a heat pump and new windows?** The heat pump changes the water flow, and that can look like better windows. To tell them apart:

- Add sensors for the flow **and** the return now, before the work. If you cannot, read both at the boiler on a cold day and enter the difference with the heating curve.
- Keep the same sensors after the work, or add those of the heat pump after the old ones in the settings. Do not remove the old ones: they hold the time before.

### Whole house

Type in the gas meter in the card, with the date that you read it. You can add readings from the past, and tap a saved one to change it. Readings from the same winter, one to four weeks apart, are the most useful. A heat meter or gas meter sensor in the settings does this for you.

To be reminded, turn on **Weekly gas reading** in the settings and select your phone, a day and a time. The notification has a field for the reading, so you do not have to open Home Assistant. On an iPhone, hold the notification to see it. The answer shows the gas used per day, so a typing mistake is easy to see and to correct. The reminder pauses in warm weeks. If Home Assistant was off at that time, it comes after the start, up to two days late.

After a change, the card compares the heat that the house needs in the same weather and with the same room temperature. This is the best proof for windows and insulation, because radiators and valves have no influence on it. It needs 6 cold weeks before the work and 6 after it.

### Automations and agents

| Sensor                       | Meaning                                                                               |
| ---------------------------- | ------------------------------------------------------------------------------------- |
| Needed flow temperature      | For the house and for each room, on the coldest day                                   |
| Limiting room                | The room that needs the hottest water                                                 |
| Heat loss                    | Of the whole house, in W/K                                                            |
| Heat load on the coldest day | Of the whole house, in kW, with hot water                                             |
| Heat pump alone down to      | The outdoor temperature down to which the planned heat pump needs no help             |
| Gas use per day              | Of the boiler in the last 7 days, in m³                                               |
| Gas for hot water            | Its part of the gas in the last 7 days, in %                                          |
| Boiler efficiency            | An estimate from the return temperature, in %                                         |
| Status                       | Diagnostic: ready, collecting nights, heating curve missing, or a sensor without data |
| Good nights                  | Diagnostic, for each room: nights that count, and why others were skipped             |

The action `house_fingerprint.get_results` returns everything as one answer, for example for a weekly review by an agent.

If you also use [Solar Energy Insights](https://github.com/windmark/ha-solar-energy-insights), its Scenario lab starts from the measured flow temperature.

The efficiency of a heat pump is not measured here.

## How it works

The heat from the radiator equals the heat that the room loses. The room is measured at night, when there is no sun. This balance gives one number for each night: the size of the radiator against the heat loss of the room. [docs/design.md](docs/design.md) explains the method, its errors and its limits.

The results are calculated from the long-term statistics, once a day at 07:00. No data leaves your home. The integration only reads. It never controls your heating.

This is not a heat load calculation by a professional. Use it to ask better questions.

## Develop

See [AGENTS.md](AGENTS.md).
