# scan-splitter

Splits scanner sheets into one image per document (invoice, receipt, ticket) and
names each file `<YYYYMMDD> - <type> - <name>.jpg`, for example
`20261014 - verzekering - dvv.jpg`. The date is the one printed on the document
(`00000000` if none is readable). Use `--no-date` to leave it out. Types: parking, factuur, verzekering, belasting, vervoer, overig.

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

Existing files are never overwritten: a name clash gets `_1`, `_2`, ... before the
extension, for example `20261014 - verzekering - dvv_1.jpg`.

## Use as a library

`pip install git+https://github.com/woutersf/scan-splitter.git` gives you `split_scans` (`make_client`, `detect`, `make_name`, `unique`) and `send_documents` (`recipient`, `send_files`). The scan loop in boekhouding-automatisatie uses them.

---

By [Frederik Wouters](https://frederikwouters.be).

## Mail to the bookkeeper

    .venv/bin/python send_documents.py            # dry run, lists what would be sent
    .venv/bin/python send_documents.py --send     # really send

`factuur`, `parking` and `vervoer` go to `MAIL_AANKOPEN`, `belasting` and `verzekering`
to `MAIL_DIVERS`, `overig` is never sent. One mail per file. Sent files are remembered in
`.sent.json` in the split folder, so nothing is mailed twice. Test with
`--to you@example.com` first (those mails are not recorded as sent).
