# karta-energy

Energy tools for [kartaCMS](https://kartacms.com), the open-source geospatial CMS. **Experimental: tools and how they work can still change.**

| Tool | What it answers |
|---|---|
| [`available-land`](available-land/README.md) | How much land in each region could hold wind or solar parks, and how many megawatts at most? |

A tool is a container that Karta runs as one step of a recipe. It gets layers and settings, and gives back a new layer. It has no internet access and none of Karta's passwords. Each tool also works without Karta, from the command line.

See it on a map: [Room for wind and solar in France](https://demo.kartacms.com/m/room-for-wind-and-solar).

## Use one

There are no released images here yet. Either build one from source, as the tool's README says, or use the image of `available-land` that comes with a Karta release: [custom tools in Karta's documentation](https://kartacms.com/docs/operate/custom-tools/).

## Make your own

[Write a custom tool](https://kartacms.com/docs/guides/write-a-custom-tool/). `karta_tool.py` here is a copy from the kartaCMS release named in `KARTA_VERSION`.

## Licence

[MIT](LICENSE).
