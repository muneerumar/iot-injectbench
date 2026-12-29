"""Plant-only uncertainty: which noise sources are on, and their magnitudes.

The twin never reads this. Magnitudes come from the ``noise`` section of the nominal
parameter table; the boolean flags let tests switch every source off.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FLAGS = ("process", "sensor", "disturbances", "drift", "weather")


class NoiseConfig(BaseModel):
    """Flags and magnitudes for plant noise, disturbances and drift."""

    model_config = ConfigDict(extra="forbid")

    process: bool = True
    sensor: bool = True
    disturbances: bool = True
    drift: bool = True
    weather: bool = True

    # process noise
    zone_temp_process_std_k: float = 0.01
    plug_draw_rel_std: float = 0.03
    base_load_rel_std: float = 0.05
    # sensor noise (standard deviations)
    zone_temp_sensor_std_k: float = 0.2
    cold_temp_sensor_std_k: float = 0.3
    ppm_sensor_std: float = 5.0
    ppm_sensor_rel_std: float = 0.02
    power_sensor_rel_std: float = 0.01
    flow_sensor_std_lpm: float = 0.1
    occupancy_false_negative_prob: float = 0.05
    # weather
    outdoor_noise_std_k: float = 0.8
    outdoor_ar_phi: float = 0.98
    # drift
    drift_pct_per_day: float = 1.0

    def disabled(self) -> NoiseConfig:
        """Copy with every noise source switched off (plant becomes the nominal model)."""
        return self.model_copy(update=dict.fromkeys(FLAGS, False))


class StructuralConfig(BaseModel):
    """Plant-only model-form (structural) mismatch, used when ``Plant(structural=True)``.

    The twin always stays a 1R1C model with nominal parameters. With structural mismatch on,
    the plant differs in *model form*, not only in parameter values:

    * zones are 2R2C: an air node (fraction ``zone_air_fraction`` of the 1R1C capacitance)
      coupled through ``zone_inner_ua_w_per_k`` to a slow wall/furniture node, which is
      coupled to outdoors through the rest of the envelope resistance, so
      ``R_inner + R_outer = R`` and the steady state equals the 1R1C one. Gains (HVAC,
      people, solar) enter the air node;
    * HVAC and refrigeration compressors keep a minimum on time and a minimum off time;
    * every temperature sensor has a constant bias drawn once from N(0, bias_std);
    * refrigeration capacity drops by ``refrigeration_derate`` while the condenser air is
      above ``derate_above_c`` (condenser outdoors or in the room, per cold room).
    """

    model_config = ConfigDict(extra="forbid")

    zone_air_fraction: float = 0.2
    zone_inner_ua_w_per_k: float = 500.0
    zone_substeps: int = 6
    min_on_off_min: int = 3
    temp_sensor_bias_std_k: float = 0.3
    refrigeration_derate: float = 0.10
    derate_above_c: float = 30.0


class TwinConfig(BaseModel):
    """Twin estimator options (site YAML ``twin:`` section).

    ``door_assumption``: an observed open cold-room door is assumed to close
    ``door_close_assumption_min`` minutes after it was first observed open (``"close"``,
    the default; if it has been open longer, it is assumed to close after one more
    minute), or to stay open for the whole rollout (``"persist"``, the Phase 1 behaviour,
    kept for an ablation).
    """

    model_config = ConfigDict(extra="forbid")

    door_assumption: Literal["close", "persist"] = "close"
    door_close_assumption_min: float = Field(default=2.0, ge=0.0)
