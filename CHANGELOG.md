# Changelog

All tools share one version. The tools are experimental.

## 0.3.0

**Needs Karta 0.15.0 or later**, as before. Saved recipes keep working.

### node-areas

- New tool: the land nearest to each node of a grid, cut at your boundaries. Its result can be the regions of `available-land`. `deploy/compose.node-areas.yaml` adds it to a Karta that has the first tool.

### available-land

- It measures where the regions are, and no longer trusts what the file says about that. If a file was wrong, for example after shapes were deleted, `crs: auto` could choose a system centred on another place.
- A broken shape with several corners less than a nanometre or so apart could disappear when it was repaired: a region then had no result, and an excluded area counted as available. It is rare, and now the shape stays.
- Regions with a field named `karta_fid` or `karta_geom` no longer stop the run.
- No default changed. Code that both tools need moved to `shared.py`.

## 0.2.0

**Needs Karta 0.15.0 or later:** the tools speak its new protocol, OGC API - Processes 1.0. `deploy/compose.karta-energy.yaml` adds them to a Karta that you host yourself.

### available-land

- New optional inputs `nature`, `water` and `roads`, each with a distance: `nature_distance_m`, `water_distance_m`, `roads_distance_m`. `excluded_areas` has one too: `excluded_areas_distance_m`.
- New optional input `elevation`, with the setting `max_slope_pct`. It has no default.
- New output field `unknown_slope_pct`. It is empty without `elevation`.
- New optional input `resource`, a raster of wind or sun, with the output fields `resource_mean` and `unknown_resource_pct`: the average over the available land.
- New script `to_pypsa.py`: writes the result as a table of limits for a PyPSA model. `example` has a small model that uses it.
- One note now names every layer that wasn't given. It replaces the note about excluded areas.
- The README has a comparison with atlite in four countries. It corrects the earlier claim that PyPSA's settings give 0.4 to 0.9 % more land for wind: it was 0.5 to 22 %.

No default changed. A recipe without the new inputs and settings gives the same numbers as 0.1.0.

## 0.1.0

Not released here: `available-land` as it came from kartaCMS 0.14.0.
