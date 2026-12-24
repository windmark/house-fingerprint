# Changelog

## Unreleased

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
