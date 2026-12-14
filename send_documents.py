#!/usr/bin/env python3
"""Mail the split documents to the bookkeeper.

  factuur, parking, vervoer   -> MAIL_AANKOPEN
  belasting, verzekering      -> MAIL_DIVERS
  overig                      -> not sent (check by hand)

One mail per file. Sent files are remembered in `.sent.json` inside the folder, so a
file is never mailed twice. Nothing is sent unless you pass --send (default is a dry run).

Usage:
    .venv/bin/python send_documents.py [DIR] [--send] [--limit N] [--to ADDRESS]

--to sends every mail to one address instead (use it to test with yourself).
Settings come from .env: SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM,
MAIL_AANKOPEN, MAIL_DIVERS.
"""
import argparse
import json
import os
import re
import smtplib
import ssl
import sys
import time
from email.message import EmailMessage
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_DIR = Path.home() / "Downloads" / "oboekhouding_output" / "split"
ROUTES = {
    "factuur": "MAIL_AANKOPEN",
    "parking": "MAIL_AANKOPEN",
    "vervoer": "MAIL_AANKOPEN",
    "belasting": "MAIL_DIVERS",
    "verzekering": "MAIL_DIVERS",
}
# '<YYYYMMDD> - <type> - <name>[_n].jpg'
NAME_RE = re.compile(r"^(?:\d{8} - )?(?P<type>[a-z]+) - (?P<name>.+?)(?:_\d+)?$")


def route(path: Path):
    m = NAME_RE.match(path.stem)
    return ROUTES.get(m.group("type")) if m else None


def main():
    load_dotenv(Path(__file__).parent / ".env")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir", type=Path, nargs="?", default=DEFAULT_DIR)
    ap.add_argument("--send", action="store_true", help="really send (default: dry run)")
    ap.add_argument("--limit", type=int, help="send at most N files")
    ap.add_argument("--to", help="send everything to this address instead of the bookkeeper")
    args = ap.parse_args()

    ledger_path = args.dir / ".sent.json"
    ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else {}
    files = sorted(p for p in args.dir.glob("*.jpg") if p.name not in ledger)

    todo, skipped = [], []
    for p in files:
        key = route(p)
        (todo if key else skipped).append((p, key))
    for p, _ in skipped:
        print(f"skip (not mailed): {p.name}")
    if args.limit:
        todo = todo[: args.limit]

    env = os.environ
    for p, key in todo:
        to = args.to or env.get(key, "")
        print(f"{'SEND' if args.send else 'would send'}: {p.name} -> {to or 'MISSING ' + key}")
    if not args.send or not todo:
        print(f"{len(todo)} to mail, {len(skipped)} skipped, {len(ledger)} already sent. Use --send to mail.")
        return

    need = ["SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"]
    missing = [k for k in need if not env.get(k)]
    if missing:
        sys.exit(f"missing in .env: {', '.join(missing)}")

    smtp = smtplib.SMTP(env["SMTP_HOST"], int(env.get("SMTP_PORT", 587)), timeout=30)
    smtp.starttls(context=ssl.create_default_context())
    smtp.login(env["SMTP_USER"], env["SMTP_PASSWORD"])
    sent = 0
    try:
        for p, key in todo:
            to = args.to or env.get(key)
            if not to:
                print(f"FAIL {p.name}: {key} not set")
                continue
            msg = EmailMessage()
            msg["From"] = env["SMTP_FROM"]
            msg["To"] = to
            msg["Subject"] = p.stem
            msg.set_content(f"{p.stem}\n\nAutomatisch verstuurd.")
            msg.add_attachment(p.read_bytes(), maintype="image", subtype="jpeg", filename=p.name)
            try:
                smtp.send_message(msg)
            except Exception as e:
                print(f"FAIL {p.name}: {e}")
                continue
            sent += 1
            if not args.to:  # test mails to yourself do not count as sent
                ledger[p.name] = {"to": to, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                ledger_path.write_text(json.dumps(ledger, indent=1))
            print(f"sent {p.name} -> {to}")
            time.sleep(1)
    finally:
        smtp.quit()
    print(f"done: {sent} mailed")


if __name__ == "__main__":
    main()
