"""Names shared by the modules."""

DOMAIN = "house_fingerprint"

SUBENTRY_ROOM = "room"
SUBENTRY_CURVE = "curve"
SUBENTRY_CHANGE = "change"

CONF_OUTDOOR = "outdoor_sensors"
CONF_FLOW = "flow_sensor"
CONF_RETURN = "return_sensor"
CONF_DESIGN = "design_temperature"
CONF_METERS = "heat_meters"
CONF_GAS_FACTOR = "gas_factor"
CONF_BURNER = "burner_energy"
CONF_HOT_WATER = "hot_water_energy"
CONF_CURVE_SETTING = "curve_setting"
CONF_PUMP = "heat_pump_output"
CONF_ROOMS = "rooms"
CONF_MORE_ROOMS = "more_rooms"

CONF_TEMPERATURE = "temperature_sensor"
CONF_DEMAND = "demand_sensor"
CONF_TARGET = "target_temperature"
CONF_COUNTS = "counts"
CONF_GOAL = "goal_flow"

CONF_DESIGN_FLOW = "design_flow"
CONF_OFFSET = "offset"
CONF_SPREAD = "spread"
CONF_NIGHT_REDUCTION = "night_reduction"

CONF_START = "start"
CONF_END = "end"
CONF_CHANGED_ROOMS = "changed_rooms"
CONF_NEW_HEATING = "new_heating"

CONF_REMINDER = "reminder"
CONF_PHONES = "phones"
CONF_DAY = "day"
CONF_TIME = "time"

DEFAULT_DESIGN = -14.0
DEFAULT_TARGET = 20.0
DEFAULT_DESIGN_FLOW = 55.0
DEFAULT_SPREAD = 5.0
# 1 m³ of gas holds about 10.3 kWh. A condensing boiler delivers about 92 % of it.
DEFAULT_GAS_FACTOR = 9.5
