#!/usr/bin/env python3
"""Split scanned sheets into one image per document (invoice, receipt, ticket).

Each scan is sent to Claude, which returns a bounding box per separate document.
A sheet with one document is copied as is. A sheet with several is cropped.
Files are named '<YYYYMMDD> - <type> - <name>.jpg' (date printed on the document, 00000000 if
unreadable; --no-date drops it) (parking, factuur, verzekering, belasting,
vervoer, else overig). Name clashes get _1, _2, ... before the extension (never overwrites)

Usage:
    .venv/bin/python split_scans.py INPUT_DIR [--out DIR] [--limit N] [--dry-run]

Backends (picked automatically, or force with --backend openai|api|cli):
  openai: OpenAI compatible gateway, set OPENAI_BASE_URL and OPENAI_API_KEY
  api:    Anthropic API, set ANTHROPIC_API_KEY
  cli:    the logged in `claude` command (your Claude account)
Settings are read from the environment or from a .env file next to this script.
"""
import argparse
import base64
import io
import re
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageOps

MODEL = "claude-sonnet-5-5"
DEFAULT_OUT = Path.home() / "Downloads" / "oboekhouding_output" / "split"
EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
DEFAULT_OPENAI_MODEL = "eu-gemini-3.5-flash-cloud"
SEND_MAX = 1568  # long edge sent to the model
PAD = 0.006  # padding around each box, fraction of the image
TYPES = ["parking", "factuur", "verzekering", "belasting", "vervoer"]
FALLBACK_TYPE = "overig"
FULL_PAGE = 0.85  # one box covering more than this of the sheet = keep the whole sheet

TOOL = {
    "name": "report_documents",
    "description": "Report the separate paper documents visible on the scanned sheet.",
    "input_schema": {
        "type": "object",
        "properties": {
            "documents": {
                "type": "array",
                "description": "One entry per physically separate document, in reading order.",
                "items": {
                    "type": "object",
                    "properties": {
                        "type": {
                            "type": "string",
                            "enum": TYPES + [FALLBACK_TYPE],
                            "description": "parking: parking ticket or receipt. factuur: regular invoice or shop/restaurant receipt. verzekering: insurance document. belasting: tax document. vervoer: transport ticket or receipt (train, bus, taxi, plane, fuel). overig: none of these.",
                        },
                        "date": {
                            "type": "string",
                            "description": "Date printed on the document itself (issue, invoice, purchase or ticket date), as YYYY-MM-DD. Day first formats like 14.10.2026 are 14 October 2026. Empty string if no date is readable.",
                        },
                        "name": {
                            "type": "string",
                            "description": "For parking, factuur, verzekering, vervoer: the vendor or company name as printed (short, e.g. 'DVV', 'Q-Park', 'NMBS'). For belasting: the kind of tax (e.g. 'btw', 'personenbelasting', 'vennootschapsbelasting'). For overig: a short description.",
                        },
                        "box": {
                            "type": "array",
                            "items": {"type": "integer"},
                            "minItems": 4,
                            "maxItems": 4,
                            "description": "[left, top, right, bottom] on a 0 to 1000 scale relative to the image width and height. Must enclose the whole document including all of its text, with a tight margin.",
                        },
                    },
                    "required": ["type", "name", "date", "box"],
                },
            }
        },
        "required": ["documents"],
    },
}

PROMPT = """This is a scan of a flatbed scanner bed. It holds one or more separate paper documents \
(invoices, till receipts, tickets, letters). Find every physically separate document and give its bounding box.

For each document also give its type, its date and a name (vendor, or tax kind for belasting).

Rules:
- A multi page sheet or a single invoice is ONE document. Return its box (the full paper area).
- Several receipts or tickets lying next to or below each other are SEPARATE documents, one box each.
- Each box must contain the complete document, including long thin receipts down to their last line, \
and any folded or curled edges. Do not cut off text.
- Ignore empty scanner background, shadows and scanner edge marks.
- Coordinates are integers 0 to 1000 relative to the image size: [left, top, right, bottom].
Call report_documents."""


def load_image(path: Path) -> Image.Image:
    return ImageOps.exif_transpose(Image.open(path)).convert("RGB")


def ask_cli(img: Image.Image) -> list:
    """Use the logged in `claude` CLI (your Claude account, no API key)."""
    small = img.copy()
    small.thumbnail((SEND_MAX, SEND_MAX))
    with tempfile.TemporaryDirectory() as tmp:
        small.save(Path(tmp) / "scan.jpg", quality=88)
        cmd = [
            "claude", "-p", "Read the image file scan.jpg in the current directory.\n\n" + PROMPT,
            "--model", "sonnet", "--output-format", "json", "--allowedTools", "Read",
            "--no-session-persistence",
            "--json-schema", json.dumps(TOOL["input_schema"]),
        ]
        r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"claude CLI failed: {(r.stderr or r.stdout)[:300]}")
    out = json.loads(r.stdout)
    if out.get("is_error"):
        raise RuntimeError(f"claude CLI error: {out.get('result')}")
    return (out.get("structured_output") or {}).get("documents", [])


def parse_json_loose(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0)) if m else {}


def ask_openai(client, model: str, img: Image.Image) -> list:
    """Any OpenAI compatible gateway (chat completions with an image)."""
    small = img.copy()
    small.thumbnail((SEND_MAX, SEND_MAX))
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=88)
    url = "data:image/jpeg;base64," + base64.standard_b64encode(buf.getvalue()).decode()
    content = [
        {"type": "image_url", "image_url": {"url": url}},
        {"type": "text", "text": PROMPT},
    ]
    try:
        resp = client.chat.completions.create(
            model=model,
            max_tokens=2000,
            temperature=0,
            messages=[{"role": "user", "content": content}],
            tools=[{"type": "function", "function": {
                "name": TOOL["name"], "description": TOOL["description"], "parameters": TOOL["input_schema"]}}],
            tool_choice={"type": "function", "function": {"name": TOOL["name"]}},
        )
        calls = resp.choices[0].message.tool_calls
        if calls:
            return json.loads(calls[0].function.arguments).get("documents", [])
        text = resp.choices[0].message.content or ""
        return parse_json_loose(text).get("documents", [])
    except Exception as first:
        # gateway may not support tools: ask for plain JSON instead
        content[1]["text"] = PROMPT + '\n\nAnswer with ONLY a JSON object: {"documents": [{"type": ..., "name": ..., "box": [l, t, r, b]}]}'
        resp = client.chat.completions.create(
            model=model, max_tokens=2000, temperature=0,
            messages=[{"role": "user", "content": content}],
        )
        try:
            return parse_json_loose(resp.choices[0].message.content or "").get("documents", [])
        except Exception:
            raise first


def ask_claude(client, img: Image.Image) -> list:
    if client is None:
        return ask_cli(img)
    if isinstance(client, tuple):  # (openai client, model)
        return ask_openai(client[0], client[1], img)
    small = img.copy()
    small.thumbnail((SEND_MAX, SEND_MAX))
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=88)
    data = base64.standard_b64encode(buf.getvalue()).decode()
    resp = client.messages.create(
        model=MODEL,
        max_tokens=2000,
        tools=[TOOL],
        tool_choice={"type": "tool", "name": "report_documents"},
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}},
                {"type": "text", "text": PROMPT},
            ],
        }],
    )
    for block in resp.content:
        if block.type == "tool_use":
            return block.input.get("documents", [])
    return []


USE_DATE = True
NO_DATE = "00000000"


def doc_date(doc: dict) -> str:
    m = re.match(r"\s*(\d{4})-(\d{1,2})-(\d{1,2})", str(doc.get("date") or ""))
    if m:
        y, mo, d = (int(g) for g in m.groups())
        if 1990 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}{mo:02d}{d:02d}"
    return NO_DATE


def make_name(doc: dict) -> str:
    """'<YYYYMMDD> - <type> - <name>', e.g. 20261014 - verzekering - dvv."""
    kind = doc.get("type") if doc.get("type") in TYPES else FALLBACK_TYPE
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", str(doc.get("name") or "onbekend"))
    name = re.sub(r"\s+", " ", name).strip(" .") or "onbekend"
    base = f"{kind} - {name.lower()}"
    return f"{doc_date(doc)} - {base}" if USE_DATE else base


def unique(out: Path, base: str, taken: set) -> str:
    """Never overwrite: a clash gets _1, _2, ... before the extension."""
    n, cand = 0, base
    while cand.lower() in taken or (out / f"{cand}.jpg").exists():
        n += 1
        cand = f"{base}_{n}"
    taken.add(cand.lower())
    return cand


def clean_box(box, w, h):
    l, t, r, b = [max(0, min(1000, v)) / 1000 for v in box]
    l, r = sorted((l, r))
    t, b = sorted((t, b))
    l, t, r, b = l - PAD, t - PAD, r + PAD, b + PAD
    px = (max(0, int(l * w)), max(0, int(t * h)), min(w, int(r * w)), min(h, int(b * h)))
    if px[2] - px[0] < 40 or px[3] - px[1] < 40:
        return None
    return px


def detect(client, img: Image.Image):
    """Ask the model for the documents on a sheet.

    Returns (boxes, whole_sheet): boxes is a list of (doc dict, (l, t, r, b) in pixels);
    whole_sheet is True when the sheet holds one document that fills the page.
    """
    w, h = img.size
    boxes = []
    for d in ask_claude(client, img):
        px = clean_box(d["box"], w, h)
        if px:
            boxes.append((d, px))
    whole_sheet = not boxes or (
        len(boxes) == 1
        and (boxes[0][1][2] - boxes[0][1][0]) * (boxes[0][1][3] - boxes[0][1][1]) > FULL_PAGE * w * h
    )
    return boxes, whole_sheet


def make_client(backend: str = "auto", model=None, env=None):
    """Build the model client. Returns (client, label); client None means the claude CLI."""
    env = os.environ if env is None else env
    if backend == "auto":
        if env.get("OPENAI_API_KEY") and env.get("OPENAI_BASE_URL"):
            backend = "openai"
        elif env.get("ANTHROPIC_API_KEY"):
            backend = "api"
        else:
            backend = "cli"
    client = None
    if backend == "api":
        from anthropic import Anthropic
        client = Anthropic()
        label = "Anthropic API"
    elif backend == "openai":
        from openai import OpenAI
        base = env["OPENAI_BASE_URL"].rstrip("/")
        if not base.endswith("/v1"):
            base += "/v1"
        model = model or env.get("OPENAI_MODEL") or DEFAULT_OPENAI_MODEL
        client = (OpenAI(base_url=base, api_key=env["OPENAI_API_KEY"]), model)
        label = f"OpenAI compatible gateway {base} ({model})"
    else:
        label = "claude CLI (your Claude account)"
    return client, label


def process(client, path: Path, out: Path, dry: bool, debug: Path, taken: set):
    img = load_image(path)
    w, h = img.size
    boxes, whole_sheet = detect(client, img)

    # debug overlay so boxes can be checked by eye
    overlay = img.copy()
    dr = ImageDraw.Draw(overlay)
    for i, (_, px) in enumerate(boxes, 1):
        dr.rectangle(px, outline=(255, 0, 0), width=max(4, w // 400))
        dr.text((px[0] + 10, px[1] + 10), str(i), fill=(255, 0, 0))
    overlay.thumbnail((1200, 1200))
    debug.mkdir(parents=True, exist_ok=True)
    overlay.save(debug / f"{path.stem}.jpg", quality=80)

    if dry:
        return 1 if whole_sheet else len(boxes)

    out.mkdir(parents=True, exist_ok=True)
    if whole_sheet:
        doc = boxes[0][0] if boxes else {}
        target = out / f"{unique(out, make_name(doc), taken)}.jpg"
        if path.suffix.lower() in (".jpg", ".jpeg"):
            shutil.copy2(path, target)
        else:
            img.save(target, quality=95)
        print(f"  -> {target.name}")
        return 1
    for d, px in boxes:
        target = out / f"{unique(out, make_name(d), taken)}.jpg"
        img.crop(px).save(target, quality=92)
        print(f"  -> {target.name}")
    return len(boxes)


def main():
    load_dotenv(Path(__file__).parent / ".env")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input_dir", type=Path)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--glob", default="*", help="filename glob inside input_dir, e.g. '20261214*'")
    ap.add_argument("--limit", type=int, help="only process the first N scans (natural order)")
    ap.add_argument("--backend", choices=["auto", "cli", "api", "openai"], default="auto",
                    help="openai: OpenAI compatible gateway (OPENAI_BASE_URL, OPENAI_API_KEY). "
                         "api: ANTHROPIC_API_KEY. cli: logged in `claude` command. "
                         "auto: first one configured, in that order")
    ap.add_argument("--model", help="model name for the openai backend (or OPENAI_MODEL)")
    ap.add_argument("--no-date", action="store_true", help="do not prefix file names with the document date (YYYYMMDD)")
    ap.add_argument("--dry-run", action="store_true", help="only write debug overlays, no crops")
    args = ap.parse_args()
    global USE_DATE
    USE_DATE = not args.no_date

    files = sorted(
        (p for p in args.input_dir.glob(args.glob) if p.suffix.lower() in EXTS),
        key=lambda p: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.name)],
    )
    if args.limit:
        files = files[: args.limit]
    if not files:
        sys.exit("no images found")

    client, label = make_client(args.backend, args.model)
    print(f"backend: {label}")
    debug = args.out.parent / "debug"
    total = 0
    taken: set = set()
    for p in files:
        try:
            n = process(client, p, args.out, args.dry_run, debug, taken)
        except Exception as e:  # keep going on a bad scan
            print(f"FAIL {p.name}: {e}")
            continue
        total += n
        print(f"{p.name}: {n} document(s)")
    print(f"done: {len(files)} scans -> {total} documents in {args.out}")


if __name__ == "__main__":
    main()
