# karta-energy: instructions for coding agents

Energy tools for [kartaCMS](https://github.com/mikoding9/kartacms). Each tool is a container that Karta runs as one step of a recipe: it gets layers and settings, and gives back one new layer of points, lines or areas. Each also works without Karta, from the command line.

The first tool is `available-land`: how much land in each region could hold wind or solar parks, and how many megawatts at most.

## What belongs here

- The tools, their tests, their images and their releases.
- **Not the protocol.** The manifest, the requests between Karta and a tool, and `karta_tool.py` belong to kartaCMS. `karta_tool.py` here is a copy from the Karta release named in `KARTA_VERSION`, and CI compares the two. Never edit it. To change it, write a request for kartaCMS: what a tool can't do today, which tool needs it, and the smallest change that helps. Then stop and tell the owner.
- To take a newer copy, copy the whole file from a Karta release, change `KARTA_VERSION`, and run every test.
- **The protocol will change.** It is experimental, and may move towards OGC API - Processes 1.0. Keep the calculation apart from it: `tool.py` uses only `job` and the manifest.
- **kartaCMS still has its own copy of `available-land`,** and releases its image. That copy gets only fixes until it is removed. New features go here. Tell the owner about a fix that both need.

## Rules that must hold

1. **A number must be right, or say that it is not known.** An empty result is better than a wrong one, and is never written as 0. Refuse input that would give a wrong number, with a sentence that says what to do.
2. **Say what a number is not.** The result is a technical ceiling, not a forecast. Wind and solar can use the same land, so their results are never added.
3. **Every default has a source.** Name it, with the date it was read, in the code and in the README. Report the values of each run in `job.used`, above all those the tool chose itself.
4. **Areas only in an equal-area coordinate system.** Refuse others.
5. **No network at run time.** A tool runs without internet and without passwords. All data comes in as inputs. Never download inside a tool, and never add a setting that holds a secret.
6. **Memory must not grow with the area.** Work in blocks. Limit the number of cells, and name a cell size that fits when the limit is reached.
7. **Input files are not trusted.** They can be broken or made to do harm. Read them with GDAL, never build a shell command or SQL from what is in them, and write only in `job.folder`.
8. **Names are a promise.** Saved recipes use the names of a tool, its inputs, its parameters and its output fields. Adding an optional one is fine. Renaming or removing one breaks other people's maps: ask the owner first.
9. **A changed default changes people's results.** It needs the owner's go, a new version and a line in the changelog that says how much the results move.

## Code

- Python 3.11 or newer. GDAL and NumPy only, from the GDAL image. A new dependency needs a reason that the owner accepts.
- `ruff` for lint and format, `pytest` for tests.
- One folder for each tool: `tool.py`, `Dockerfile`, `README.md`, `tests/`.
- Base images and GitHub Actions are pinned by digest. The container runs as a normal user, read only, without rights.
- In order of weight: few resources, easy to maintain, fast.

## Tests

- **Places counted by hand come first:** small grids where a person can work out the answer. A change to a calculation starts with one.
- Then a comparison with [atlite](https://github.com/PyPSA/atlite), the library PyPSA uses for this. Explain every difference. Don't widen a tolerance to make a test pass.
- `python tool.py check` must pass in the finished image, without a network.
- Tests need GDAL, so they run inside the image. The README of each tool has the command.
- Keep test data small and made by the tests. Real data stays out of the repository.

## Data

- Before using a dataset, write down its source, licence, year and size. Leave out what may not be passed on. Don't bundle WDPA or GADM.
- Ask the owner before each download, with source and size. Prefer the smallest extract that answers the question.
- A site that refuses automated requests is not worked around. Look for a source made for programs.

## Writing

- Plain language and short sentences, for people who know energy but not GIS, and the other way round. No superlatives, no invented numbers, no long dashes.
- Write "Karta" in text.
- Every README says what the tool can't tell you, as clearly as what it can.

## Working

- Work on a branch and open a pull request. `main` stays releasable. Squash merges.
- **Ask the owner before:** a release or tag, making anything public, a new data source, a changed default, a renamed name, and anything on the demo server.
- All tools share one version, one changelog (`CHANGELOG.md`) and one image, `ghcr.io/mikoding9/karta-energy`. Each `tool.py` names that version. A release publishes the image for amd64 and arm64 with attestations. Give people the image by its digest.
- Never print or commit passwords, keys or the contents of `.env`.
- Report failures as they are, with their output. Say what was not checked.
- The owner's current plan is in `.idea/plan.md` on their machine, if there is one. It is not in the repository.

## Licence

MIT. Start each source file with `# SPDX-License-Identifier: MIT`. Copy nothing from code under another licence without asking. Reading PyPSA's published settings and naming them as the source is fine.
