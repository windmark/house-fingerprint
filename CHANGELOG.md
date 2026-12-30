# Changelog

## Unreleased

## [0.11.0] - 2026-12-30

### Added

- The energy that a boiler counts can be used, for example from EMS-ESP. Two gas meter readings, a week apart, make it as exact as the meter. After that, one reading a month is enough.
- The card shows the boiler in the last 7 days: gas for each day, the part for hot water and an estimate of the efficiency.
- Enter the output of a heat pump you plan, and see how cold it can get before it needs help.
- The setting of the heating curve can be read from the controller. A new setting is then noted for you.
- Sensors for the gas use per day, the gas for hot water, the boiler efficiency and the heat pump.

### Changed

- Hours in which the boiler heats the hot water tank no longer count as heating water, if a sensor counts the energy for hot water. Short charges made the radiators look too small.
- The card and the status tell when new water sensors take the place of the heating curve.

### Fixed

- After water sensors were added, the advice for the heating curve stopped until 10 nights were measured.
- The card asked for water sensors that were already there.

## [0.10.1] - 2026-12-24

### Changed

- The text of a room on the card says plainly what the room gets and what you want.

### Fixed

- A room was red on the card if it would miss the wanted temperature by only a fraction of a degree.

## [0.10.0] - 2026-12-24

### Changed

- A new card: the present heating curve, what the house needs and one next step. All else opens with a tap.
- The rooms are on one scale of water temperatures. The bars are gone.

## [0.9.0] - 2026-12-24

### Added

- The card suggests the next setting of the heating curve: a small step, and only if the measured rooms stay warm enough.
- The temperature you want can be set for the whole house, and for each room.
- A room can be left out of the result for the house, for example one with floor heating.
- The card lists what to do next, for example a valve to open or a gas reading.
- A summary as text, to send to an installer or to keep.
- An optional flow temperature that you aim for. The slider starts there.
- A repair tells if a phone for the weekly reminder is gone.

### Changed

- A new room uses the temperature of the house. Only a room that is usually warmer gets its own.

### Fixed

- The weekly reminder was lost if Home Assistant was off at that time.

## [0.8.0] - 2026-12-24

**Make a backup before you update.** The settings are converted, and an older version cannot read them.

### Added

- The card shows how much stronger a radiator must be, how many rooms stay too cold, and why a change has no result yet.
- A night setback can be entered with the heating curve.
- Several flow, return and room sensors: add a new one after the old one, and the time before is kept.
- The card says "at most" if a valve seems to hold a room back.
- The heat load shows its error.
- The answer to the weekly reminder can be corrected on the phone.

### Changed

- The whole house is compared by the heat it needs in the same weather and at the same room temperature. New windows show much sooner and more surely.
- The heat of a room is taken from the whole day before the night, so a night setback no longer gives wrong results.
- The errors of an entered heating curve are larger, and more honest.
- After a new heating, the old heating curve no longer counts. Enter the new one.
- A heat or gas meter sensor needs 6 weeks instead of 10 days.
- The target of a new room starts at 20 °C or more.
- "No clear change" is now "Cannot tell yet", with the range.
- The weekly reminder pauses in warm weeks and after a new reading. A second reply no longer replaces the first one.

### Fixed

- The settings could be saved without an outdoor thermometer, and the integration stopped.
- A temperature sensor without a unit stopped the setup.
- A reading with a missing decimal point is refused.
- A reply to the reminder during a restart was lost.
- A heating curve from tomorrow made all sensors look silent.
- A valve sensor without statistics is reported.
- Winter gardens are not taken for outdoor places.

## [0.7.0] - 2026-12-24

### Added

- A weekly reminder for the gas meter. It is a notification on your phone, and you type the reading into the reply. Turn it on in the settings under "Weekly gas reading".

## [0.6.0] - 2026-12-24

### Fixed

- Two gas readings with a summer between them changed the heat loss. Such a period no longer counts.

## [0.5.0] - 2026-12-24

### Added

- The card takes the date of a gas reading, so readings from the past can be added. Tap a saved reading to change or remove it.
- A gas reading that does not fit names the other reading that it conflicts with.

## [0.4.0] - 2026-12-24

### Added

- A status sensor that tells what the integration is doing, what is missing, and when the first result can come.
- A sensor for the good nights of each room, with the reasons for skipped nights. The card shows them too.

### Changed

- The date of a heating curve says that only nights after it count.

### Fixed

- The setup showed “no data” for all rooms if it was opened right after a restart. It now uses the recorded temperatures until the sensors report.

## [0.3.0] - 2026-12-24

### Changed

- The setup finds the best thermometer of each area, the outdoor thermometers and the heating demand by itself. It asks for the heating curve right away.
- The target of a room starts at the temperature that the room usually has in winter.
- Adding a room takes only its thermometer.
- All sensors are on one device, so Home Assistant no longer asks for an area for every room. The sensors of the rooms have new names.

## [0.2.0] - 2026-12-24

### Added

- A return temperature sensor, and the spread of the heating curve. Both help to tell a heat pump apart from better windows.
- A change can be marked as new heating. The comparison then has a larger error, and no longer shows an unchanged house as better.
- A repair issue for sensors that give no data.
- The last gas reading can be removed in the card.

### Changed

- For a room with a new radiator or without its old valve, the heat loss is not compared.
- The house needs what its worst room needs, also if that room has no new nights yet.
- The errors are larger with few nights or readings.

### Fixed

- A gap in a meter, or a second meter that was added later, changed the heat loss.
- A short time between two changes could hide the result for good.
- The card did not update after the slider was used.

## [0.1.0] - 2026-12-24

### Added

- Needed flow temperature of each room and of the house on the coldest day, from the heat balance of cold nights.
- Before and after a renovation: how much less heat each room and the house lose, with the error.
- Heat loss and heat load of the whole house, from a meter sensor or from gas readings by hand.
- A dashboard card with a slider for the flow temperature, and a form for gas readings.
- The action `get_results`, for automations and agents.
