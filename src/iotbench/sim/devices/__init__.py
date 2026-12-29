"""Plant device models with physics, keyed by their ``type`` string in site configs."""

from __future__ import annotations

from iotbench.sim.core import Device
from iotbench.sim.devices.gas import GasDetector, GasValve, GasZone, VentilationFan
from iotbench.sim.devices.misc import (
    Camera,
    DoorContact,
    LeakSensor,
    OccupancySensor,
    SmartLock,
    SmartPlug,
    SmokeDetector,
    VoiceAssistant,
    WaterValve,
)
from iotbench.sim.devices.thermal import HVAC, ColdRoom, ThermalZone

DEVICE_TYPES: dict[str, type[Device]] = {
    cls.device_type: cls
    for cls in (
        ThermalZone,
        HVAC,
        ColdRoom,
        SmartLock,
        DoorContact,
        OccupancySensor,
        GasZone,
        GasValve,
        VentilationFan,
        GasDetector,
        SmokeDetector,
        WaterValve,
        LeakSensor,
        SmartPlug,
        Camera,
        VoiceAssistant,
    )
}

__all__ = ["DEVICE_TYPES"]
