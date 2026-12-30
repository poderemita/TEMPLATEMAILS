import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))
from contracts import WEIGHTS, Approval, Packet, Performance, Preflight
from reports import export, metrics, variant
from workflow import Ledger


def sample():
    return Packet.model_validate(
        {
            "campaign": {
                "id": "demo",
                "goal": "Permission to send a sketch",
                "sender": {
                    "name": "Lee",
                    "account": "lee@example.test",
                    "brand": "Paper Lab",
                    "voice": "Friendly, plainspoken",
                    "offer": "Custom guides",
                    "signature": "Lee, Paper Lab",
                },
                "segment": "Education",
                "experiment": "intro",
                "variable": "subject",
            },
            "recipient": {
                "id": "ORG-1",
                "name": "Example Studio",
                "address": "contact@example.test",
                "company": "Example Studio",
                "zone": "America/New_York",
                "suppressed": False,
                "eligibility_checked": True,
            },
            "conversation": {
                "thread": "t1",
                "event_id": "e1",
                "event": "initial",
                "occurred": datetime.now(UTC).isoformat(),
                "summary": "First contact",
            },
            "strategy": {
                "angle": "Practice between workshops",
                "rationale": "An exercise can travel home.",
                "alternative": "Staff time is unverified.",
                "hypothesis": "A guide might help.",
                "observation": 0,
                "subject_rationale": "Names the actual exercise.",
            },
            "evidence": [
                {
                    "fact": "Participants sketch a leaf.",
                    "source": "https://example.test/walk",
                    "checked_on": date.today().isoformat(),
                    "verified": True,
                    "ratings": [5, 4, 5, 5, 5],
                }
            ],
            "message": {
                "subject": "Your leaf sketch exercise",
                "alternate_subject": "A field card for the next walk",
                "body": "Hello, I noticed participants sketch a leaf on the walk. I design pocket guides. Would a sketch of a take-home card help?",
                "cta": "Permission to send a sketch",
                "ratings": {k: 5 for k in WEIGHTS},
                "blockers": [],
            },
            "sequence": [
                {
                    "trigger": "No reply",
                    "timing": "Three business days",
                    "cancel_if": "Any response",
                    "draft": "Two panels could show a leaf in two seasons. Would an example be useful?",
                },
                {
                    "trigger": "Still silent",
                    "timing": "Five more business days",
                    "cancel_if": "Any response",
                    "draft": "I will leave the two-season idea with you. Thanks for reading.",
                },
            ],
        }
    )


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Ledger(tmp.name)
        self.addCleanup(self.ledger.db.close)
        self.p = sample()
        self.version = self.ledger.stage(self.p)["version"]

    def approve(self, action="copy"):
        self.ledger.approve(
            Approval(
                version=self.version,
                action=action,
                authorization="Synthetic user decision 1",
                scope="Only this recipient and copy",
            )
        )

    def check(self, action):
        return Preflight(
            version=self.version,
            action=action,
            checked_at=datetime.now(UTC),
            latest_event="e1",
            account="lee@example.test",
            recipient="contact@example.test",
            scope="Single message"
            if action == "schedule"
            else "Only this recipient and copy",
            thread_current=True,
            no_duplicate=True,
            exclusions_clear=True,
            policy_checked=True,
            assets_checked=True,
            sender_ready=True,
        )

    def test_wrong_preflight(self):
        self.approve()
        self.approve("draft")
        check = self.check("draft")
        check.recipient = "other@example.test"
        with self.assertRaises(ValueError):
            self.ledger.reserve(self.version, "draft", check)

    def test_copy_only(self):
        self.approve()
        with self.assertRaises(ValueError):
            self.ledger.reserve(self.version, "send")
        with self.assertRaises(ValueError):
            self.ledger.reserve(self.version, "copy")

    def test_replay(self):
        self.approve()
        self.approve("draft")
        self.ledger.reserve(self.version, "draft", self.check("draft"))
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger.reserve(self.version, "draft", self.check("draft"))
        self.ledger.confirm(self.version, "draft", "CONFIRMED", "fake-id")
        with self.assertRaises(ValueError):
            self.ledger.confirm(self.version, "draft", "CONFIRMED", "fake-id")

    def test_schedule_reconciliation(self):
        self.approve()
        due = datetime.fromisoformat(self.ledger.window(self.p)["start"]) + timedelta(
            seconds=1
        )
        if due >= datetime.fromisoformat(self.ledger.window(self.p)["end"]):
            return self.skipTest("End of local window")
        self.ledger.approve(
            Approval(
                version=self.version,
                action="schedule",
                scheduled_for=due,
                authorization="Test",
                scope="Single message",
            )
        )
        self.ledger.reserve(self.version, "schedule", self.check("schedule"))
        self.assertEqual(
            self.ledger.interrupt("ORG-1", "New reply")[0]["state"], "UNKNOWN"
        )

    def test_revision(self):
        self.approve()
        self.p.message.subject = "One small illustration"
        self.assertNotEqual(self.ledger.stage(self.p)["version"], self.version)
        with self.assertRaises(ValueError):
            self.ledger.current(self.version)

    def test_interrupt(self):
        self.approve()
        self.ledger.interrupt("ORG-1", "Reply")
        with self.assertRaises(ValueError):
            self.ledger.current(self.version)
        with self.assertRaises(ValueError):
            self.ledger.stage(self.p)
        self.p.conversation.event = "question"
        self.p.conversation.event_id = "e2"
        self.ledger.stage(self.p)
        self.p.conversation.event = "silent-after-first"
        self.p.conversation.event_id = "e3"
        with self.assertRaises(ValueError):
            self.ledger.stage(self.p)

    def test_checkpoint(self):
        reopened = Ledger(self.ledger.root)
        try:
            self.assertEqual(reopened.stage(self.p)["version"], self.version)
        finally:
            reopened.db.close()

    def test_contradiction(self):
        self.p.conversation.summary = "Wrong thread"
        with self.assertRaises(ValueError):
            self.ledger.stage(self.p)

    def test_safety(self):
        self.p.message.body = "Hi {{name}}, attached is https://unknown.test"
        self.assertGreaterEqual(len(self.ledger.stage(self.p)["issues"]), 3)

    def test_quality(self):
        self.p.message.ratings["facts"] = 4
        result = self.ledger.stage(self.p)
        self.assertEqual(result["status"], "REVISION")
        with self.assertRaises(ValueError):
            self.ledger.current(result["version"])

    def test_duplicate(self):
        self.p.recipient.id = "ORG-2"
        self.p.recipient.address = "second@example.test"
        self.assertIn(
            "Near-duplicate introduction", self.ledger.stage(self.p)["issues"]
        )

    def test_learning(self):
        self.ledger.record(
            Performance(
                version=self.version,
                window_end=date.today(),
                outcomes={"sent", "delivered", "positive", "human_reply", "opt_out"},
                correction="Use shorter greetings",
            )
        )
        rows, notes = metrics(self.ledger.db)
        self.assertEqual(rows[0][6], variant(self.p))
        self.assertEqual(rows[0][15], "N/A")
        self.assertEqual(rows[0][13], 100)
        self.assertTrue(notes)
        self.assertEqual(self.ledger.stage(self.p)["status"], "STOP")

    def test_export(self):
        self.p.message.body = "=4+1"
        self.ledger.stage(self.p)
        out = Path(export(self.ledger, "sample"))
        wb = load_workbook(out / "outreach-sequence.xlsx")
        self.assertEqual(len(wb.sheetnames), 12)
        self.assertEqual(wb["Initial Outreach"]["B2"].data_type, "s")
        wb.close()
        with self.assertRaises(FileExistsError):
            export(self.ledger, "sample")

    def test_broken_links(self):
        self.p.message.body = "See https://bad.test"
        self.assertIn("Unverified link", self.ledger.stage(self.p)["issues"])

    def test_brand(self):
        self.p.campaign.sender.brand = "Other"
        with self.assertRaises(ValueError):
            self.ledger.stage(self.p)

    def test_suppression(self):
        self.ledger.block(self.p.recipient.address, "unsubscribe")
        with self.assertRaises(ValueError):
            self.approve()
        self.assertEqual(self.ledger.stage(self.p)["status"], "STOP")

    def test_schema(self):
        path = Path(__file__).parents[1] / "schemas" / "packet.schema.json"
        self.assertEqual(
            json.loads(path.read_text(encoding="utf8")), Packet.model_json_schema()
        )
