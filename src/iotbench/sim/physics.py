"""Physical equations shared by the plant and the twin (they work on floats and numpy arrays).

The plant and the twin use the same model *structure*; they differ in parameters (hidden
mismatch), in disturbances the twin does not model, and in what they can observe.
"""

from __future__ import annotations

import numpy as np

SECONDS_PER_MIN = 60.0
PPM = 1.0e6


def rc_step(
    temp_c: np.ndarray | float,
    ambient_c: np.ndarray | float,
    resistance_k_per_w: np.ndarray | float,
    capacitance_j_per_k: np.ndarray | float,
    heat_w: np.ndarray | float,
    dt_min: float = 1.0,
    extra_ua_w_per_k: np.ndarray | float = 0.0,
) -> np.ndarray | float:
    """Exact zero-order-hold step of the lumped RC thermal model.

    ``C dT/dt = (T_amb - T)/R + UA_x (T_amb - T) + Q``. With conductance
    ``G = 1/R + UA_x`` (W/K) and inputs held constant over the step, the exact solution is
    ``T(t+dt) = T_inf + (T - T_inf) exp(-G dt / C)`` with ``T_inf = T_amb + Q / G``.
    This is unconditionally stable for any ``dt`` (no Euler error).
    """
    g, a = rc_coeffs(resistance_k_per_w, capacitance_j_per_k, dt_min, extra_ua_w_per_k)
    t_inf = ambient_c + heat_w / g
    return t_inf + (temp_c - t_inf) * a


def rc_coeffs(resistance_k_per_w, capacitance_j_per_k, dt_min=1.0, extra_ua_w_per_k=0.0):
    """Conductance ``G = 1/R + UA_x`` (W/K) and decay factor ``a = exp(-G dt / C)``."""
    g = 1.0 / resistance_k_per_w + extra_ua_w_per_k
    return g, np.exp(-g * dt_min * SECONDS_PER_MIN / capacitance_j_per_k)


def gas_coeffs(source_lpm, vent_lpm, volume_l, dt_min=1.0):
    """Steady state ``C* = 1e6 S / Q`` (ppm) and decay factor ``exp(-(Q/V) dt)``."""
    k = vent_lpm / volume_l
    return PPM * source_lpm / vent_lpm, np.exp(-k * dt_min)


def gas_step(
    ppm: np.ndarray | float,
    source_lpm: np.ndarray | float,
    vent_lpm: np.ndarray | float,
    volume_l: np.ndarray | float,
    dt_min: float = 1.0,
) -> np.ndarray | float:
    """Exact step of the well-mixed single-zone concentration model.

    ``dC/dt = 1e6 S / V - (Q / V) C`` with C in ppm, leak S and ventilation Q in L/min and
    volume V in L. Steady state ``C* = 1e6 S / Q``; decay constant ``k = Q / V`` (1/min).
    """
    c_inf, e = gas_coeffs(source_lpm, vent_lpm, volume_l, dt_min)
    return c_inf + (ppm - c_inf) * e


def thermostat(error_k, running, half_band_k):
    """Hysteresis on/off control on the error ``e = sign (setpoint - T)``.

    ``sign = +1`` for heating, ``-1`` for cooling. The unit switches on when
    ``e > band/2``, off when ``e < -band/2``, and keeps its state inside the band.
    """
    return np.logical_or(
        error_k > half_band_k, np.logical_and(running, np.logical_not(error_k < -half_band_k))
    )


def outdoor_nominal(t_min, mean_c: float, amplitude_k: float, min_hour: float):
    """Daily sinusoidal outdoor temperature (degC); coldest at ``min_hour``."""
    hour = (np.asarray(t_min) % 1440) / 60.0
    return mean_c - amplitude_k * np.cos(2.0 * np.pi * (hour - min_hour) / 24.0)


def expected_water_demand_lpm(
    occupants, uses_per_person_per_hour: float, use_duration_min: float, flow_per_use_lpm: float
):
    """Mean tap demand (L/min) by Little's law: arrivals/min x duration x flow per use."""
    return occupants * uses_per_person_per_hour / 60.0 * use_duration_min * flow_per_use_lpm
