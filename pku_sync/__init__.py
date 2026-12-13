"""Daily sync of PKU Teaching Network course materials and lecture recordings."""

import os
import sys

__all__ = ["config", "auth", "discover", "recordings", "materials", "manifest"]

__version__ = "0.1.73"

if sys.platform == "darwin" and os.environ.get("PKU_DESKTOP_APP") == "1":
    from .mac_whisper import activate
    activate()
