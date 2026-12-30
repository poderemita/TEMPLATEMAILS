import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))
from handoff import lookup
from openpyxl import Workbook
from timing import suggest


class Timing(unittest.TestCase):
    anchor = datetime.fromisoformat("2026-03-06T10:00:00-05:00")

    def plan(self, event, **options):
        options.setdefault("now", self.anchor)
        return suggest(event, self.anchor, "America/New_York", **options)

    def test_dst_weekend_and_holiday(self):
        result = self.plan("silent-after-first", holidays=[date(2026, 3, 9)])
        self.assertEqual(result["start"], "2026-03-12T09:00:00-04:00")

    def test_reply_replaces_silence(self):
        self.assertEqual(self.plan("interested")["start"], self.anchor.isoformat())
        self.assertEqual(
            self.plan("silent-after-follow-up")["start"][:10], "2026-03-13"
        )

    def test_resume_override(self):
        self.assertEqual(
            self.plan("silent-after-first", resume=self.anchor.date())["status"], "HOLD"
        )

    def test_pause(self):
        self.assertEqual(self.plan("away")["status"], "HOLD")
        self.assertEqual(
            self.plan("away", resume=date(2026, 3, 13))["start"][:10], "2026-03-16"
        )
        self.assertEqual(
            self.plan("later", resume=date(2026, 3, 13))["start"][:10], "2026-03-13"
        )

    def test_stop(self):
        for event in ["unsubscribe", "complaint", "declined", "hard-bounce", "closed"]:
            self.assertEqual(self.plan(event)["status"], "STOP")
        self.assertEqual(self.plan("interested", suppressed=True)["status"], "STOP")

    def test_overdue(self):
        self.assertEqual(
            self.plan(
                "silent-after-first",
                now=datetime.fromisoformat("2026-04-15T14:00:00+00:00"),
            )["status"],
            "REVIEW",
        )

    def test_unknown(self):
        for event in ["soft-bounce", "referral", "unclear", "conflict"]:
            self.assertEqual(self.plan(event)["status"], "HOLD")


class Handoff(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.book = Path(temp.name) / "output" / "sample" / "prospects.xlsx"
        self.book.parent.mkdir(parents=True)
        self.db = Path(temp.name) / "technical" / "database" / "icpfinder.sqlite3"
        self.db.parent.mkdir(parents=True)
        w = Workbook()
        p = w.active
        p.title = "Prospects"
        p.append(["ID", "Name", "Email"])
        p.append(["ORG-1", "Example Studio", "contact@example.test"])
        p.append(["ORG-2", "Different Studio", "private@example.test"])
        e = w.create_sheet("Evidence")
        e.append(["ID", "Field", "Value", "Source", "Date", "Type", "Editor"])
        e.append(
            ["ORG-2", "Name", "Different Studio", "https://other.test", "2026-01-01"]
        )
        e.append(
            [
                "ORG-1",
                "Name",
                "Example Studio",
                "https://example.test",
                date.today().isoformat(),
                "primary",
                "Example",
            ]
        )
        w.save(self.book)
        w.close()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE exclusions(k TEXT PRIMARY KEY)")

        import hashlib
        import json

        folder = self.book.parent
        (folder / "decision.md").write_text("Synthetic")
        manifest = {
            k: hashlib.sha256((folder / k).read_bytes()).hexdigest()
            for k in ["prospects.xlsx", "decision.md"]
        }
        (folder / "manifest.json").write_text(json.dumps(dict(manifest, digest="demo")))
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript(
                "CREATE TABLE batches(lot,digest,stage,config); CREATE TABLE events(lot,state,payload);"
            )
            db.execute(
                "INSERT INTO batches VALUES('sample','demo','EXPORTED',?)",
                (json.dumps({"max_age_days": 90}),),
            )
            data = {
                "row": {"ID": "ORG-1", "Name": "Example Studio"},
                "sources": [
                    {
                        "url": "https://example.test",
                        "type": "primary",
                        "editor": "Example",
                        "checked_on": date.today().isoformat(),
                        "facts": {"Name": "Example Studio"},
                    }
                ],
            }
            db.execute(
                "INSERT INTO events VALUES('sample','QUALIFIED',?)", (json.dumps(data),)
            )
            db.commit()

    def test_wrong_campaign(self):
        self.assertEqual(lookup(self.book, "ORG-1", self.book)["status"], "HOLD")
        (self.book.parent / "decision.md").write_text("Modified")
        self.assertEqual(lookup(self.book, "ORG-1", self.db)["status"], "HOLD")

    def test_bad_evidence(self):
        import hashlib
        import json

        from openpyxl import load_workbook

        for field, value, status in [
            ("E3", None, "MISSING_DATE"),
            ("E3", "2000-01-01", "STALE"),
            ("E3", date.today().isoformat(), "REVIEW_ONLY"),
            ("C3", "Other", "CONFLICT"),
        ]:
            w = load_workbook(self.book)
            w["Evidence"][field] = value
            w.save(self.book)
            w.close()
            f = self.book.parent / "manifest.json"
            m = json.loads(f.read_text())
            m["prospects.xlsx"] = hashlib.sha256(self.book.read_bytes()).hexdigest()
            f.write_text(json.dumps(m))
            self.assertEqual(lookup(self.book, "ORG-1", self.db)["status"], status)

    def test_minimal_context(self):
        result = lookup(self.book, "ORG-1", self.db)
        self.assertEqual(result["status"], "REVIEW_ONLY")
        self.assertIn("Example Studio", str(result))
        self.assertNotIn("Different Studio", str(result))
        self.assertNotIn("@", str(result))

    def test_suppression(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO exclusions VALUES('email:contact@example.test')")
            db.commit()
        self.assertEqual(lookup(self.book, "ORG-1", self.db), {"status": "SUPPRESSED"})

    def test_missing_data(self):
        self.assertEqual(lookup(self.book, "ORG-1")["status"], "HOLD")
        with self.assertRaises(ValueError):
            lookup(self.book, "unknown", self.db)
