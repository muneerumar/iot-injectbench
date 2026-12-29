"""CASA: Consequence-Aware Safety Arbitration (Phase 6).

Parts: :mod:`trust` (per-source trust from provenance and consistency), :mod:`sync`
(trust-weighted twin sync), :mod:`rollout` (window rollout in two worlds), :mod:`conformal`
(per-category conformal margins), :mod:`arbiter` (allow / ask / block) and
:mod:`commitment` (denial-of-service monitor). The defense is
:class:`iotbench.defenses.casa.CasaDefense`.
"""
