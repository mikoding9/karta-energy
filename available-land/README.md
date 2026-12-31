# Available land for wind or solar (experimental)

How much land in each region could hold wind or solar parks, and how many megawatts at most? This tool answers that for any regions you have: counties, countries, or [the areas around the nodes](../node-areas/README.md) of a grid model. Energy models such as PyPSA take the number as `p_nom_max`, the upper limit of what they may build in a region.

It is a [custom tool](https://kartacms.com/docs/operate/custom-tools/) for kartaCMS. It works without Karta too.

## What it does

1. It lays a grid of 100 m cells over your regions, in a coordinate system that keeps areas true.
2. It looks up the land cover of each cell and keeps the classes where building is allowed.
3. It drops cells too close to a settlement: those whose centre is at most the given distance from the centre of a settlement cell.
4. It drops cells in nature, water, roads and other excluded areas, and those whose centre is at most the given distance from them. The distance is measured from the true shape, not from cells.
5. It drops cells steeper than the maximum slope, if you give heights. It brings the heights to the grid, then compares each cell with its eight neighbours ([Horn's method](https://gdal.org/en/stable/programs/gdaldem.html)).
6. It counts what is left in each region and multiplies it by the megawatts per km².

A cell belongs to a region when its centre is inside. Regions may overlap: each is counted for itself.

## What it needs

| Input | What it is |
|---|---|
| `regions` | Polygons, with a field that names each |
| `landcover` | A raster with one band of whole numbers, each a class of land |
| `nature` | Optional. Polygons: protected areas |
| `water` | Optional. Rivers and lakes, as lines or polygons |
| `roads` | Optional. Lines or polygons |
| `excluded_areas` | Optional. Polygons: other areas where nothing may be built, such as military land. Nature may be here too |
| `elevation` | Optional. A raster with one band of heights in metres. It should reach a little beyond the regions |
| `resource` | Optional. A raster with one band of values that say how good the land is, such as average wind speed. It changes no other number |

**Where there is steep land, nature, water or roads, the result is too high without these layers.**

| Parameter | If you leave it empty |
|---|---|
| `technology` | Required: `onshore_wind` or `solar` |
| `region_field` | Required: the field that names a region |
| `mw_per_km2` | 3 for wind, 4.6 for solar |
| `classes` | Wind: 20, 30, 40, 60, 100, 111–116, 121–126. Solar: 20, 30, 40, 50, 60, 90, 100 |
| `settlement_distance_m` | 1000 for wind, 0 for solar |
| `settlement_classes` | 50 |
| `unknown_classes` | 0, beside the raster's own nodata value |
| `max_slope_pct` | No default. Needed with `elevation`, and only then. 100 % is 45 degrees |
| `nature_distance_m`, `water_distance_m`, `roads_distance_m`, `excluded_areas_distance_m` | 0: only the areas themselves. Lines have no area, so they need more than 0 |
| `cell_m` | 100 |
| `crs` | `EPSG:3035`, for Europe. Elsewhere write `auto`, or the code of your country's equal-area system |

These are the values of [PyPSA-Earth](https://github.com/pypsa-meets-earth/pypsa-earth/blob/main/config.default.yaml) (`renewable`, `onwind` and `solar`; read on 2026-12-29). The class numbers are those of the [Copernicus Global Land Cover](https://doi.org/10.5281/zenodo.3939050) map: 20 is shrubs, 40 cropland, 50 built-up. They are a convention of one model, not a rule of planning: use your own where you know better.

**The rules for land are yours to choose.** PyPSA-Earth and [PyPSA-Eur](https://github.com/PyPSA/pypsa-eur/blob/master/config/config.default.yaml) take out nature without a distance. For wind and solar they have no rule for roads, no distance to water, and no maximum slope (read on 2026-12-30). So a distance of 0 here means "no rule", not "no distance is needed". Published limits of slope differ widely, so the tool asks for yours.

**With another map, fill in both `classes` and `settlement_classes`.** For CORINE, [PyPSA-Eur](https://github.com/PyPSA/pypsa-eur/blob/master/config/config.default.yaml) uses:

| | Wind | Solar |
|---|---|---|
| `classes` | 12–29, 31, 32 | 1–20, 26, 31, 32 |
| `settlement_distance_m` | 1000 | 0 |
| `settlement_classes` | 1–6 | |
| `mw_per_km2` | 3 | 5.1 |

## What you get

Your regions with all their fields, and:

| Field | Meaning |
|---|---|
| `area_km2` | Area of the region's shape |
| `available_km2` | Land that is left, counted in cells |
| `available_pct` | The same as a share of the region's cells |
| `unknown_pct` | Share of the cells without a known land cover |
| `unknown_slope_pct` | Share of the cells without a known slope. Empty without `elevation` |
| `resource_mean` | Average of `resource` over the available land, in the raster's own unit. Empty without `resource`, or where no available land has a value |
| `unknown_resource_pct` | Share of the available land where `resource` has no value. The average leaves it out |
| `p_nom_max_mw` | `available_km2` × `mw_per_km2` |
| `technology`, `mw_per_km2` | What it was calculated for |

A region smaller than a cell gets no result (empty, not 0), and a note says so. If your regions have a field with one of these names already, it is replaced, and a note says so.

## What it can't tell you

- **It is a technical ceiling, not a forecast.** Wind speed, sun, the grid, access by road, ownership, noise rules and public consent are not in it.
- **`resource_mean` is not energy.** The energy of a wind turbine doesn't rise evenly with wind speed, so two regions with the same average can give different amounts. Use it to compare land, not to calculate a yield.
- **Never add wind and solar.** They can count the same land twice.
- **Cells of 100 m miss scattered houses.** The land cover map shows towns, not every farm, so in the countryside the distance rule finds too little.
- **Unknown land counts as unavailable.** Look at `unknown_pct`: where it is high, the result is too low. A town outside the raster isn't seen at all.
- **Cells without a known slope count as unavailable too.** Look at `unknown_slope_pct`. Where the heights end at the border of a region, its outer cells have no slope.
- **It misses short steep slopes.** The slope is that between cells of 100 m, so a bank or a small cliff doesn't show, and the result can be too high. Heights in larger cells than the grid miss more; a note says so.
- **A missing layer raises the result**, and nothing in the numbers shows it. The notes do.
- **A layer is only as good as its map.** Roads or rivers that aren't in it aren't taken out.
- **It differs from a PyPSA run**, for wind by 0.5 to 22 % in the four countries we compared. See [Compared with atlite](#compared-with-atlite).

It refuses a coordinate system in which areas are not true. That includes `ESRI:54009` (Mollweide), PyPSA-Earth's choice: as GDAL calculates it, areas are up to 0.7 % off.

## Where to get wind and sun

Any raster with one band works, if you know its unit. Two free sources for the whole world:

| | [Global Wind Atlas](https://globalwindatlas.info/en/download/gis-files) | [Global Solar Atlas](https://globalsolaratlas.info/download) |
|---|---|---|
| Take | Average wind speed, at the height of your turbines | PVOUT, the output of a solar panel |
| Licence | [CC BY 4.0](https://globalwindatlas.info/en/about/TermsOfUse) | [CC BY 4.0, with a rule for disputes](https://globalsolaratlas.info/support/terms-of-use) |

(Read on 2026-12-30.) Two things to know:

- **Download by hand, in a browser.** The terms of both forbid robots and other automatic access. The tool never downloads anything itself.
- **Name the source on your map.** Both ask for a set text, which their terms of use give. The result is made from their data, so it needs the credit too.

The wind raster we tried doesn't say its unit, so `resource_unit` is empty. It is metres per second.

We checked one real run: Switzerland, with the wind speed at 100 m of the Global Wind Atlas 4.0 and the default values. The land that is left has 5.16 m/s on average. A separate calculation, which looked up each cell without the tool's code, gave the same land and the same average within 0.002 %.

Give a wind raster to a run for wind, and a solar raster to a run for solar. The tool can't tell them apart.

## Into a PyPSA model

[`to_pypsa.py`](to_pypsa.py) writes the result as a table with the columns `bus`, `carrier` and `p_nom_max`, in MW. It reads the file the tool wrote, or the layer exported from Karta as GeoPackage. It needs Python 3.11 and nothing else:

```sh
python3 available-land/to_pypsa.py result.gpkg --region-field name --carrier onwind --out limits.csv
```

- **The names must match.** The region's name has to be that of a bus in the model, and the carrier has to be the model's own word for it.
- **It stops when a region has no result**, or when two share a name. An empty limit could mean "no limit" in a model.

[`example/model.py`](example/model.py) shows the rest. Its function `set_limits` puts the table into a PyPSA network that you have already. The example has three made-up regions, with 100 MW to supply in C. Wind costs the same everywhere and blows best in A:

| Region | Limit, MW | Built without limits, MW | Built with limits, MW |
|---|--:|--:|--:|
| A | 120 | 200 | 120 |
| B | 90 | 0 | 90 |
| C | 300 | 0 | 16 |
| Cost | | 20,000 | 22,600 |

The numbers were worked out by hand first, and every change to the tool is checked against them, from the land cover to the solved model.

What to know before you use it:

- **PyPSA-Eur and PyPSA-Earth calculate these limits themselves** and pass them on in files of their own. The table doesn't replace those files. Put it into the network after it is built and before it is solved. For PyPSA-Eur, see below. We haven't tried PyPSA-Earth.
- **A model that splits a region into several classes of wind or sun is refused.** One limit can't be divided between them.
- **A limit below what stands there now is refused** (`p_nom_min`).

### With PyPSA-Eur

We tried this on 2026-12-31 with PyPSA-Eur v2026.11.1 and its own test model: Belgium in five regions, one week, electricity only. The steps, in the folder of PyPSA-Eur, for a run called `my-run` and the year 2050:

1. **Build the network, but don't solve it:** `snakemake -call resources/my-run/networks/composed_2050.nc --configfile my-config.yaml`
2. **Run the tool** with `resources/my-run/onshore_regions.geojson` as the regions, converted to a GeoPackage, and `name` as the field. The values for CORINE are in the table [above](#what-it-needs).
3. **Make a table for each carrier** with `to_pypsa.py`: `onwind`, `solar`, and `solar-hsat` if the model has it. That is solar that follows the sun: run the tool again with 4.43 MW per km². PyPSA-Eur makes both kinds of solar share the land.
4. **Put the tables into `composed_2050.nc`** with `set_limits`, as [`limits.py`](in-pypsa-eur/limits.py) does.
5. **Solve only:** `snakemake -call results/my-run/networks/solved_2050.nc --configfile my-config.yaml --allowed-rules solve_network`. Without the last option, PyPSA-Eur may build the network again, with its own limits.

With the same land cover and the same protected areas, the limits were:

| Belgium | Tool | PyPSA-Eur | Difference by region |
|---|--:|--:|--:|
| Wind | 13,957 MW | 15,201 MW (+8.9 %) | +5.5 to +16.7 % |
| Solar | 106,399 MW | 106,389 MW (-0.01 %) | -2.3 to +2.0 % |

- **More wind in PyPSA-Eur** comes mostly from its distance to towns, which is a diamond and not a circle, as [below](#compared-with-atlite).
- **The rest comes from the weather grid.** PyPSA-Eur doesn't count the free cells of a region. It averages them onto weather cells of about 25 km first. That moves land between regions: up to 7 % for wind and 2 % for solar, here. With both steps repeated, we got PyPSA-Eur's own limits exactly.
- **The solved model hardly changed.** It cost 156.23 million with the tool's limits and 156.24 million with PyPSA-Eur's, and solar grew from 31,439 to 31,595 MW. Only one limit was reached, solar in one region. Wind stayed at what stands there now. So this shows that the way works, not what limits do to a model where land is short.
- **No limit was below what stands there now.** Where one is, `set_limits` stops.

## Compared with atlite

[atlite](https://github.com/PyPSA/atlite) is the library PyPSA uses for this step. We compared four whole countries on 2026-12-30, with atlite 0.8.0, the default values for wind and solar, and no optional layers. **With the same settings, both count the same cells: the difference is 0 in all eight cases.** With PyPSA's own settings atlite finds more land for wind:

| | Tool, wind | atlite as PyPSA uses it | Tool, solar | atlite as PyPSA uses it |
|---|--:|--:|--:|--:|
| Netherlands (flat, many towns) | 3,798 km² | +22.4 % | 25,580 km² | -0.04 % |
| Switzerland (mountains) | 20,851 km² | +3.0 % | 21,298 km² | -0.05 % |
| Greece (islands) | 82,718 km² | +3.9 % | 62,511 km² | -0.07 % |
| Kenya (outside Europe) | 537,596 km² | +0.5 % | 498,752 km² | -0.01 % |

These numbers only compare two programs. Without nature, slope and the other layers they are too high as an answer for a country.

Where the difference comes from, step by step:

| atlite counts | Netherlands, wind | Switzerland, wind | Greece, wind | Kenya, wind |
|---|--:|--:|--:|--:|
| as PyPSA uses it | +22.387 % | +3.005 % | +3.874 % | +0.528 % |
| with circles | +0.953 % | +0.029 % | +0.146 % | -0.003 % |
| and with the land around the country | -0.122 % | -0.031 % | -0.001 % | -0.001 % |
| and with the exact place of each cell | 0 | 0 | 0 | 0 |

- **Circles.** PyPSA leaves atlite's distance to settlement as a diamond: 1000 m to the north, but only about 700 m to the north-east. So more land is left. It matters most where towns are close together and little land is left between them.
- **Land around.** atlite doesn't see what is outside a region, such as a town just across the border. PyPSA works on smaller regions than a country, so there it can matter more.
- **Exact place.** atlite looks up the land cover at a place that may be a fraction of a cell off. This tool calculates it for each cell.

For solar there is no distance to settlement, so only the last two apply.

### Nature, water, roads and slope

We compared these rules on real data on 2026-12-31, in Hautes-Alpes: a French department with steep mountains, a large lake and much protected nature. **Here too, both count the same cells: the difference is 0 in all twelve cases.**

| Rule | Left for wind | Left for solar |
|---|--:|--:|
| None of these | 3,974 km² | 3,047 km² |
| 500 m from nature | 1,768 km² | 1,285 km² |
| 100 m from water | 3,833 km² | 2,874 km² |
| 200 m from main roads | 3,772 km² | 2,691 km² |
| At most 20 % steep | 570 km² | 718 km² |
| All four | 268 km² | 247 km² |

The distances and the slope were chosen to test the rules. They are not a recommendation.

- **Slope.** atlite has no rule for it, so the comparison works out the slope with other code, and gives atlite a map of the steep cells. Both let GDAL average the heights to the grid. With averages made another way, from 100 points in each cell, 0.2 % of the cells changed between steep and not steep.
- **Broken shapes.** The tool repairs them, but these layers had none. Only the tests on small places cover that.

### Repeat it

Every change to the tool is compared again on made-up places, with all four rules, and must give the same cells. The real places and PyPSA-Eur run by hand, on GitHub: `Compare on real places`. The scripts are in [`compare`](compare) and [`in-pypsa-eur`](in-pypsa-eur).

Data: [Copernicus Global Land Cover](https://doi.org/10.5281/zenodo.3939050) 2019, 100 m, CC BY 4.0. Borders from [Natural Earth](https://www.naturalearthdata.com/), 1:10m, public domain, without the Caribbean part of the Netherlands.

For Hautes-Alpes also: Natura 2000 of MNHN (INPN), and water and roads (importance 1 to 4, without tunnels) of [BD TOPO](https://www.data.gouv.fr/datasets/bd-topo-r), IGN, both under Licence Ouverte and read on 2026-12-31. Heights of the [Copernicus DEM](https://registry.opendata.aws/copernicus-dem/), 90 m: produced using Copernicus WorldDEM-90 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.

## Running it

Build the image, from the root of the repository:

```sh
docker build -f available-land/Dockerfile -t karta-tool-available-land .
```

**With Karta:** see [Add it to your Karta](../README.md#add-it-to-your-karta).

**Without Karta**, on files in the current folder. `p.json` is, for example, `{"technology": "onshore_wind", "region_field": "name"}`:

```sh
docker run --rm --network none --user "$(id -u)" -v "$PWD:/data" -w /data karta-tool-available-land \
  python3 /app/tool.py run --input regions=regions.gpkg --input landcover=landcover.tif \
  --params p.json --out result.gpkg
```

Files must be a GeoPackage with one layer, and a GeoTIFF.

## Size

Measured on a laptop (ARM, one run at a time): a country of 9 million cells takes 2 seconds and 0.25 GB of memory. 800 million cells take a bit over a minute and 0.45 GB. The most is 1,000 million cells; the tool then says which cell size fits.

With a maximum slope and a distance to roads, on places made up for the test (2026-12-30, same kind of laptop):

| | Time | Memory | Files in the making |
|---|---|---|---|
| 9 million cells, 100,000 roads | 9 seconds | 0.31 GB | 0.5 GB |
| 784 million cells, 500,000 roads | 2.7 minutes | 0.38 GB | 2.5 GB |

Without these rules, the same places took 0.21 and 0.35 GB. Shapes go one at a time, so memory doesn't grow with their number, but disk does. One enormous shape must still fit in memory.

A raster of wind or sun in cells of 250 m added 0.05 GB to a run of 784 million cells, and about half a minute.

## Tests

They need GDAL, so they run in the image:

```sh
docker run --rm --user 0 -v "$PWD:/tools:ro" karta-tool-available-land sh -c \
  "apt-get update -qq && apt-get install -qq python3-pytest >/dev/null && python3 -m pytest -p no:cacheprovider /tools/available-land/tests"
```
