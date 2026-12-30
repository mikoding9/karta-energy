# Changelog of available-land

## 0.2.0 (not released)

- New optional inputs `nature`, `water` and `roads`, each with a distance: `nature_distance_m`, `water_distance_m`, `roads_distance_m`. `excluded_areas` has one too: `excluded_areas_distance_m`.
- New optional input `elevation`, with the setting `max_slope_pct`. It has no default.
- New output field `unknown_slope_pct`. It is empty without `elevation`.
- One note now names every layer that wasn't given. It replaces the note about excluded areas.

No default changed. A recipe without the new inputs and settings gives the same numbers as 0.1.0.

## 0.1.0

The tool as it came from kartaCMS 0.14.0.
