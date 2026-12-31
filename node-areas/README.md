# Areas around the nodes of a grid (experimental)

Which land belongs to which node? This tool gives each node of a grid, such as a substation, all the land that is nearer to it than to any other node (a Voronoi diagram), cut at the boundaries of your land. Grid models such as PyPSA use such areas to decide how much wind and solar each node can have.

The result can be the `regions` of [`available-land`](../available-land/README.md), which then says how many megawatts fit in each area.

It is a [custom tool](https://kartacms.com/docs/operate/custom-tools/) for kartaCMS. It works without Karta too.

## What it needs

| Input | What it is |
|---|---|
| `nodes` | Points, with a field that names each. At most 100,000 |
| `boundaries` | Polygons: the land to divide, such as a country |

| Setting | Meaning |
|---|---|
| `node_field` | Required: the field that names a node |
| `cross_boundaries` | May an area cross from one polygon into the next? Default: no |
| `crs` | `EPSG:3035`, for Europe. Elsewhere write `auto`, or the code of your country's equal-area system |

**Choose `cross_boundaries` with care.** With "no", each polygon is divided on its own, among the nodes in it. That is right for countries, and [PyPSA-Eur](https://github.com/PyPSA/pypsa-eur/blob/v2026.11.1/scripts/base_network.py) also divides each country on its own (read on 2026-12-31). With "yes", all polygons are one piece of land. That is usually right for provinces, which a grid doesn't stop at.

## What you get

One area for each node, with all its fields, and:

| Field | Meaning |
|---|---|
| `node_area_km2` | Size of the area. `available-land` adds its own `area_km2`, of the same shape |
| `nodes_here` | How many nodes are in this exact place |

If your nodes have a field with one of these names already, it is replaced, and a note says so.

**Notes tell you about the special cases:**

- **Several nodes in one place**, such as two voltages of one substation, get one area. It has the fields of the first node, and a note names the others. Keep only the nodes you want before you start, if it matters which one that is.
- **A node outside the boundaries** is left out, and its neighbours get the land. A metre is allowed, because a point on a border can fall beside it when coordinates are converted.
- **A polygon without a node** belongs to no area. The note says how many km² that is. This only happens when areas may not cross boundaries.

- **A country inside another one** that isn't cut out of it: a node in both belongs to the smaller one.

It stops when a node has no name, when one name stands for different places, and when the boundaries overlap by more than 0.01 % and areas may not cross them. Smaller overlaps can be in two areas, and a note says so from 0.01 km².

## What it can't tell you

- **The nearest node isn't always the one a park would connect to.** The tool knows nothing about lines, voltage, free capacity, cost, mountains or water.
- **Distance is in a straight line**, also across a bay or a valley.
- **An area is only as good as the nodes.** A missing substation gives its land to the neighbours, and nothing in the numbers shows it.
- **It can't draw areas across the line of 180 degrees**, where east meets west, such as in Fiji or the far east of Russia. It stops there.
- **It isn't the area that a grid company serves.** Those have borders of their own.

## Different from PyPSA

PyPSA-Eur and PyPSA-Earth also give land to the nearest node, but they measure in degrees. Away from the equator a degree to the east is shorter than a degree to the north, so some land goes to a node that isn't the nearest. This tool measures in metres.

We compared both ways on made-up nodes, in two countries side by side, with GeoPandas, the library that both models use:

| Size of the land | Nodes | Land at another node in degrees | Half of the areas change by more than | Most |
|---|--:|--:|--:|--:|
| Belgium | 60 | 18 % | 16 % | 78 % |
| France | 400 | 16 % | 11 % | 55 % |
| The Nordic countries | 400 | 35 % | 18 % | 201 % |

**Drawn on the same plane, the tool and GeoPandas give the same areas.** Every change to the tool checks that again. The scripts are in [`compare`](compare).

So for a PyPSA model, use the areas of the model itself if its results must match an earlier run. PyPSA-Eur writes them to `onshore_regions.geojson`.

Two more differences: PyPSA-Eur moves a node outside its land to the nearest region, and among nodes in one place it prefers a substation of low voltage.

**Not checked:** a real grid. A flat map can't keep every distance true either. With random nodes spread over Europe, 0.4 % of the land went to another node in EPSG:3035 than on the globe. The tool stops when distances are more than 10 % wrong, and says so in a note from 2 %.

## Running it

Both tools are in one image. Build it from the root of the repository:

```sh
docker build -f available-land/Dockerfile -t karta-tool-available-land .
```

**With Karta:** see [Add it to your Karta](../README.md#add-it-to-your-karta).

**Without Karta**, on files in the current folder. `p.json` is, for example, `{"node_field": "name"}`:

```sh
docker run --rm --network none --user "$(id -u)" -v "$PWD:/data" -w /data karta-tool-available-land \
  python3 /app/node_areas.py run --input nodes=nodes.gpkg --input boundaries=country.gpkg \
  --params p.json --out areas.gpkg
```

Then give `areas.gpkg` to `available-land` as `regions`, with the same field as `region_field`.

Files must be a GeoPackage with one layer.

## Size

On made-up land, on a laptop (ARM, 2026-12-31, four runs at once):

| Nodes | Points in the boundary | Time | Memory |
|--:|--:|--:|--:|
| 1,000 | 10,000 | 0.2 seconds | 0.14 GB |
| 10,000 | 200,000 | 6 seconds | 0.21 GB |
| 100,000 | 20,000 | 9 seconds | 0.40 GB |
| 20,000 | 1,000,000 | 1 minute | 0.41 GB |

A very detailed coast costs the most. The nodes and the boundaries must fit in memory.

## Tests

They need GDAL, so they run in the image:

```sh
docker run --rm --user 0 -v "$PWD:/tools:ro" karta-tool-available-land sh -c \
  "apt-get update -qq && apt-get install -qq python3-pytest >/dev/null && python3 -m pytest -p no:cacheprovider /tools/node-areas/tests"
```
