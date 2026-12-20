"""Driver registry.

PRIORITY decides which protocol handles a command when a TV speaks several
(e.g. an LG TV with webOS + Google Cast + DLNA). Brand-native protocols come first.
"""

from .adb import ADBDriver
from .androidtv import AndroidTVDriver
from .base import Context, Driver, Offline, PairingRequired, TVError, friendly_error
from .cast import CastDriver
from .dlna import DLNADriver
from .playstation import PlayStationDriver
from .roku import RokuDriver
from .samsung import SamsungDriver
from .sony import SonyDriver
from .vizio import VizioDriver
from .webos import WebOSDriver

DRIVERS: dict[str, type[Driver]] = {
    cls.key: cls
    for cls in (RokuDriver, WebOSDriver, SamsungDriver, SonyDriver, VizioDriver,
                AndroidTVDriver, ADBDriver, CastDriver, DLNADriver, PlayStationDriver)
}

PRIORITY = ["roku", "webos", "samsung", "sony", "vizio", "androidtv", "adb", "cast", "dlna", "playstation"]

# Per-capability overrides of PRIORITY.
CAP_PRIORITY = {
    "now_playing": ["playstation", "cast", "roku", "webos", "sony", "androidtv", "adb", "vizio", "samsung", "dlna"],
    "volume_set": ["webos", "sony", "vizio", "dlna", "cast"],
}

__all__ = [
    "DRIVERS", "PRIORITY", "CAP_PRIORITY", "Context", "Driver", "Offline", "PairingRequired",
    "TVError", "friendly_error",
]
