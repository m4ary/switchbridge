"""SwitchBridge: show third-party switches in UniFi Network as UniFi switches."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("switchbridge")
except PackageNotFoundError:  # running from a source tree without installation
    __version__ = "0+unknown"
