# scan-splitter

Splits scanner sheets into one image per document (invoice, receipt, ticket) and
names each file `<type> - <name>.jpg`, for example `parking - q-park.jpg` or
`verzekering - dvv.jpg`. Types: parking, factuur, verzekering, belasting, vervoer, overig.

A vision model finds a bounding box per document. A sheet with one document is
copied as is. A sheet with several is cropped.

## Setup

    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    cp .env.example .env   # then fill in one backend

Backends: an OpenAI compatible gateway, the Anthropic API, or the logged in
`claude` CLI (see `.env.example`). Force one with `--backend openai|api|cli`.

## Use

    .venv/bin/python split_scans.py INPUT_DIR [--glob 'scan*.jpeg'] [--limit 3] [--dry-run]

Crops go to `~/Downloads/oboekhouding_output/split/` (change with `--out`).
Overlays with the detected boxes go to `debug/` next to it, to check the result by eye.
Use `--dry-run` to only write the overlays.
