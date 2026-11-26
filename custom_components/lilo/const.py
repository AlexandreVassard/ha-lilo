"""Constants for the Lilo integration."""

from datetime import time, timedelta

DOMAIN = "lilo"

MANUFACTURER = "Prêt à Pousser"
MODEL = "Lilo"

# Config entry options holding the schedule run by Home Assistant.
CONF_START = "start"
CONF_END = "end"
CONF_BRIGHTNESS = "brightness"

# Schedule used when none is stored and the Lilo has no usable one.
DEFAULT_START = time(8, 0)
DEFAULT_END = time(20, 0)

# Brightness used to turn the light on until another one is chosen.
DEFAULT_BRIGHTNESS = 100

# A scheduled switch that cannot reach the Lilo is retried this many times.
SCHEDULE_RETRIES = 5
SCHEDULE_RETRY_DELAY = timedelta(minutes=1)
