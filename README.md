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

The target temperature of each room starts at the temperature that the room usually has in winter. A heating demand sensor of the room is found too. You can change both in the settings of the room.

Did you change the heating curve before? Add the older settings with **Add heating curve**, with the day you set each one.

Then add the card **House Fingerprint** to a dashboard.

## Use

### Rooms

A room needs 10 good nights. A night is good if it is cold, the heating is on and the room temperature is steady.

Check the target temperature of each room. A room that you keep cool on purpose must not set the flow temperature of the whole house.

Open the valves of the rooms that you want to measure. A closed valve looks like a small radiator.

### Changes

Select **Add change** for work such as new windows, insulation or a heat pump. Set the first and the last day. If a room gets a new radiator or loses its thermostatic valve, select it there. For a heat pump, a new pump or a hydraulic balancing, switch on **New heat source, pump or water flow**.

After the work, the card compares nights with the same outdoor temperature. It says "No clear change" if the difference is smaller than the error.

**Do you plan a heat pump and new windows?** The heat pump changes the water flow, and that can look like better windows. To tell them apart:

- Add sensors for the flow **and** the return now, before the work. If you cannot, read both at the boiler on a cold day and enter the difference with the heating curve.
- Keep the same sensors after the work, or add new ones for the heat pump.

### Whole house

Type in the gas meter in the card, with the date that you read it. You can add readings from the past, and tap a saved one to change it. Readings from the same winter, one to four weeks apart, are the most useful. A heat meter or gas meter sensor in the settings gives a result sooner.

To be reminded, turn on **Weekly gas reading** in the settings and select your phone, a day and a time. The notification has a field for the reading, so you do not have to open Home Assistant. On an iPhone, hold the notification to see it. The answer shows the gas used per day, so a typing mistake is easy to see.

The heat loss in W/K is the best proof for windows and insulation, because radiators have no influence on it.

### Automations and agents

| Sensor                       | Meaning                                                                               |
| ---------------------------- | ------------------------------------------------------------------------------------- |
| Needed flow temperature      | For the house and for each room, on the coldest day                                   |
| Limiting room                | The room that needs the hottest water                                                 |
| Heat loss                    | Of the whole house, in W/K                                                            |
| Heat load on the coldest day | Of the whole house, in kW, with hot water                                             |
| Status                       | Diagnostic: ready, collecting nights, heating curve missing, or a sensor without data |
| Good nights                  | Diagnostic, for each room: nights that count, and why others were skipped             |

The action `house_fingerprint.get_results` returns everything as one answer, for example for a weekly review by an agent.

If you also use [Solar Energy Insights](https://github.com/windmark/ha-solar-energy-insights), its Scenario lab starts from the measured flow temperature. The heat loss is not the same number: the Scenario lab subtracts free heat from it, this integration does not.

## How it works

At night there is no sun, so the heat from the radiator equals the heat that the room loses. This balance gives one number for each night: the size of the radiator against the heat loss of the room. [docs/design.md](docs/design.md) explains the method, its errors and its limits.

The results are calculated from the long-term statistics, once a day at 07:00. No data leaves your home. The integration only reads. It never controls your heating.

This is not a heat load calculation by a professional. Use it to ask better questions.

## Develop

See [AGENTS.md](AGENTS.md).
