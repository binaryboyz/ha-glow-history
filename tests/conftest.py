"""Test-only shim: HA 2026.10's recorder test fixture autospecs functions whose annotations name
types imported only under TYPE_CHECKING, which Python 3.14 evaluates lazily. Make them resolvable."""
import importlib

from sqlalchemy.orm.session import Session
from homeassistant.components.recorder.core import Recorder

for _name in (
    "homeassistant.components.recorder.migration",
    "homeassistant.components.recorder.core",
    "homeassistant.components.recorder.util",
    "homeassistant.helpers.recorder",
):
    _m = importlib.import_module(_name)
    for _k, _v in (("Session", Session), ("Recorder", Recorder)):
        if not hasattr(_m, _k):
            setattr(_m, _k, _v)
