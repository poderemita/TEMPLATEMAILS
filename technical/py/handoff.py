"""Read one verified prospect from a trusted local ICPFINDER installation."""

import argparse
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

from openpyxl import load_workbook


def lookup(book, prospect_id, database=None):
    installation = Path.home() / ".codex" / "skills" / "icpfinder" / "technical" / "py"
    if not (installation / "storage.py").is_file():
        raise RuntimeError(
            "Use manual review. ICPFINDER identity rules are unavailable."
        )
    if not prospect_id.strip():
        raise ValueError("Provide a stable prospect ID")
    sys.path.insert(0, str(installation))
    try:
        from storage import identities
    finally:
        sys.path.pop(0)
    book = book.resolve()
    wb = load_workbook(book, read_only=True, data_only=False)

    def matches(tab):
        rows = wb[tab].iter_rows()
        fields = [cell.value for cell in next(rows)]
        if "ID" not in fields or len(set(fields)) != len(fields):
            raise ValueError("Review workbook headers")
        for row in rows:
            if str(row[fields.index("ID")].value).casefold() != prospect_id.casefold():
                continue
            if any(cell.data_type == "f" for cell in row):
                raise ValueError("Resolve formula cells before handoff")
            yield dict(zip(fields, [cell.value for cell in row]))

    try:
        records = list(matches("Prospects"))
        if len(records) != 1:
            raise ValueError("Expected one unique prospect ID")
        r = records[0]
        if any(
            str(r.get(k)).strip().casefold() in ("yes", "1", "true", "sim")
            for k in ("do_not_contact", "NaoContatar")
        ):
            return {"status": "SUPPRESSED"}
        if database is None or not database.is_file():
            return {"status": "HOLD", "reason": "Check current campaign exclusions"}
        folder = book.parent
        expected = folder.parent.parent / "technical" / "database" / "icpfinder.sqlite3"
        if (
            folder.parent.name != "output"
            or database.resolve() != expected
            or book.name != "prospects.xlsx"
        ):
            return {"status": "HOLD", "reason": "Campaign path mismatch"}
        with closing(
            sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            if any(
                db.execute("SELECT 1 FROM exclusions WHERE k=?", (k,)).fetchone()
                for k in identities(r)
            ):
                return {"status": "SUPPRESSED"}
            try:
                manifest = json.loads(
                    (folder / "manifest.json").read_text(encoding="utf8")
                )
                batch = db.execute(
                    "SELECT digest,stage,config FROM batches WHERE lot=?",
                    (folder.name,),
                ).fetchone()
                if (
                    not batch
                    or batch[:2] != (manifest["digest"], "EXPORTED")
                    or any(
                        hashlib.sha256((folder / name).read_bytes()).hexdigest()
                        != manifest[name]
                        for name in ("prospects.xlsx", "decision.md")
                    )
                ):
                    return {
                        "status": "HOLD",
                        "reason": "Unverified batch or modified export",
                    }
                age = int(json.loads(batch[2])["max_age_days"])
                matches_db = [
                    json.loads(row[0])
                    for row in db.execute(
                        "SELECT payload FROM events WHERE lot=? AND state='QUALIFIED' AND json_extract(payload,'$.row.ID')=?",
                        (folder.name, r["ID"]),
                    )
                ]
                if len(matches_db) != 1 or any(
                    r.get(k) != v for k, v in matches_db[0]["row"].items()
                ):
                    return {
                        "status": "CONFLICT",
                        "reason": "Prospect differs from the approved campaign record",
                    }
            except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
                return {"status": "HOLD", "reason": "Campaign verification unavailable"}
        evidence = list(matches("Evidence"))
        for e in evidence:
            if not e.get("Date"):
                return {"status": "MISSING_DATE"}
            try:
                elapsed = (date.today() - date.fromisoformat(e["Date"])).days
            except (TypeError, ValueError):
                return {"status": "REVALIDATION_REQUIRED"}
            if elapsed < 0 or elapsed > age:
                return {"status": "STALE" if elapsed > age else "REVALIDATION_REQUIRED"}
            if (
                not e.get("Source")
                or not e.get("Value")
                or e["Value"] != r.get(e.get("Field"))
            ):
                return {"status": "CONFLICT"}
        expected_sources = {
            (s["url"], s["type"], s["editor"], s["checked_on"], k)
            for s in matches_db[0]["sources"]
            for k in s["facts"]
        }
        if expected_sources != {
            (e["Source"], e.get("Type"), e.get("Editor"), e["Date"], e["Field"])
            for e in evidence
        }:
            return {
                "status": "CONFLICT",
                "reason": "Evidence differs from the approved batch",
            }
        if not any(
            e.get("Field") == "Name"
            and e.get("Value") == r.get("Name")
            and e.get("Source")
            for e in evidence
        ):
            raise ValueError("Missing identity evidence")
        keep = {
            "Name",
            "Niche",
            "Region",
            "Website",
            "Experience",
            "Project",
            "Specialty",
            "Role",
            "Event",
            "Community",
            "Products",
            "Instagram",
            "YouTube",
            "LinkedIn",
        }
        facts = [
            {k: e[k] for k in ("Field", "Value", "Source", "Date")}
            for e in evidence
            if e.get("Field") in keep
            and e.get("Value") == r.get(e["Field"])
            and e.get("Source")
        ]
        return {
            "status": "REVIEW_ONLY",
            "ID": r["ID"],
            "batch": folder.name,
            "digest": batch[0],
            "facts": facts,
            "suggested_hook": r.get("Hook"),
            "warning": "Recheck sources, opt-outs, thread history, and permissions. This is not send approval.",
        }
    finally:
        wb.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("book", type=Path)
    cli.add_argument("prospect_id")
    cli.add_argument("database", type=Path)
    print(json.dumps(lookup(**vars(cli.parse_args())), indent=2, ensure_ascii=False))
