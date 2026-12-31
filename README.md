# karta-energy

Energy tools for [kartaCMS](https://kartacms.com), the open-source geospatial CMS. **Experimental: tools and how they work can still change.**

| Tool | What it answers |
|---|---|
| [`available-land`](available-land/README.md) | How much land in each region could hold wind or solar parks, and how many megawatts at most? |
| [`node-areas`](node-areas/README.md) | Which land is nearest to which node of a grid? Its result can be the regions of `available-land`. **Not released yet:** it needs an image that you build yourself |

A tool is a container that Karta runs as one step of a recipe. It gets layers and settings, and gives back a new layer. It has no internet access and none of Karta's passwords. Each tool also works without Karta, from the command line.

See it on a map: [Room for wind and solar in France](https://demo.kartacms.com/m/room-for-wind-and-solar).

## Use one

### Add it to your Karta

You need a Karta that you host yourself, 0.15.0 or later, with `karta-worker`, and Docker 28 or later.

1. **Choose the image.** Take the newest one from the [releases page](https://github.com/mikoding9/karta-energy/releases), with its digest. Or build it yourself, on the machine where Karta runs, and use the name `karta-energy`:

   ```sh
   docker build -f available-land/Dockerfile -t karta-energy .
   ```

2. **Copy [`deploy/compose.karta-energy.yaml`](deploy/compose.karta-energy.yaml)** into the `deploy` folder of your Karta.
3. **Change two lines in Karta's `.env`.** If `COMPOSE_FILE` names other files already, keep them, but take out `deploy/compose.tool-available-land.yaml`: that is Karta's own, older copy of the same tool.

   ```sh
   COMPOSE_FILE=deploy/compose.yaml:deploy/compose.karta-energy.yaml
   KARTA_ENERGY_IMAGE=ghcr.io/mikoding9/karta-energy:X.Y.Z@sha256:...
   ```
4. **Run `docker compose up -d`.** The tool is then a step that you can choose when you make a layer with a recipe.

**For `node-areas` too**, copy [`deploy/compose.node-areas.yaml`](deploy/compose.node-areas.yaml) beside the first file, and add it to the end of `COMPOSE_FILE`: `:deploy/compose.node-areas.yaml`. It is the same image in a second container, which takes about 40 MB while it waits. The image of 0.2.0 doesn't have this tool: use 0.3.0 or later, or build it yourself.

Saved recipes with `available-land` keep working, and keep their numbers.

- **Memory:** each tool may use 1 GB, for one run at a time. `KARTA_ENERGY_MEMORY` and `KARTA_ENERGY_RUNS` change that.
- **Disk:** files in the making need space. A run with 500,000 roads took 2.5 GB.
- **Karta says that your regions aren't areas?** Karta up to 0.15.0 does that with a GeoJSON file that has both Polygon and MultiPolygon shapes. Convert the file with GDAL, and upload the result as a new layer:

  ```sh
  ogr2ogr -nlt MULTIPOLYGON regions.gpkg regions.geojson
  ```
- **Tools of your own:** if you set `KARTA_TOOLS` yourself, add `available-land=http://karta-energy:8080` to it, and for the second tool `node-areas=http://karta-node-areas:8080`, with commas between.

### Without Karta

Each tool also runs from the command line. Its README says how.

## Make your own

[Write a custom tool](https://kartacms.com/docs/guides/write-a-custom-tool/). `karta_tool.py` here is a copy from the kartaCMS release named in `KARTA_VERSION`.

## Licence

[MIT](LICENSE).
