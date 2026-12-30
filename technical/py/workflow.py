"""Local ledger. No network access, mail delivery, booking, or scheduling."""

import hashlib
import json
import re
import sqlite3
from datetime import UTC, date, datetime
from difflib import SequenceMatcher
from pathlib import Path
from zoneinfo import ZoneInfo

from contracts import WEIGHTS, Packet
from handoff import lookup
from timing import STOP, suggest


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def encode(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False)


def utc():
    return datetime.now(UTC)


def variant(p):
    if not p.campaign.experiment:
        return "Control"
    return "AB"[int(digest(p.campaign.experiment + "|" + p.recipient.address), 16) % 2]


def normalized(p):
    text = p.message.body.casefold()
    for x in [p.recipient.name, p.recipient.company]:
        text = text.replace(x.casefold(), " ")
    return " ".join(re.findall(r"\w+", text))


def audit(p, db):
    m = p.message
    score = sum(m.ratings[k] * w for k, w in WEIGHTS.items()) / 5
    obs = [
        sum(a * b for a, b in zip(e.ratings, [20, 25, 20, 15, 10])) / 5
        for e in p.evidence
    ]
    issues = list(m.blockers)
    if score < 90 or m.ratings["facts"] < 5:
        issues.append("Editorial revision required")
    if not p.recipient.eligibility_checked:
        issues.append("Eligibility unconfirmed")
    if any(
        not e.verified
        or not 0 <= (date.today() - e.checked_on).days <= p.campaign.max_age_days
        for e in p.evidence
    ):
        issues.append("Revalidate evidence")
    if p.conversation.event == "initial":
        if (
            not m.alternate_subject
            or m.alternate_subject.casefold() == m.subject.casefold()
            or len(p.sequence) < 2
        ):
            issues.append("Missing distinct subjects or conditional follow-ups")
        if re.match(r"(?i)^(re|fw|fwd)\s*:", m.subject):
            issues.append("False thread prefix")
    copy = "\n".join(
        [
            m.subject,
            m.alternate_subject or "",
            m.body,
            p.campaign.sender.signature,
            *[s.draft for s in p.sequence],
        ]
    )
    if re.search(
        r"(?i)\{\{.*?\}\}|\[[^\]\n]{1,80}\]|<[^>]+>|\b(TBD|TODO|INSERT HERE)\b|\{[^}]+\}",
        copy,
    ):
        issues.append("Unresolved placeholder or markup")
    if any(not a.access_checked for a in m.assets):
        issues.append("Unverified asset")
    if re.search(r"(?i)\b(attach(ed|ment)?|enclosed)\b", m.body) and not m.assets:
        issues.append("Missing attachment")
    for url in re.findall(r"https?://[^\s<>]+", m.body):
        if url.rstrip(".,;)") not in {a.reference for a in m.assets}:
            issues.append("Unverified link")
    if p.conversation.event == "initial":
        body = normalized(p)
        for (other,) in db.execute(
            "SELECT body FROM versions WHERE address!=? AND event='initial' AND current=1",
            (p.recipient.address,),
        ):
            if SequenceMatcher(None, body, other, autojunk=False).ratio() >= 0.88:
                issues.append("Near-duplicate introduction")
                break
    return {"score": score, "observations": obs, "issues": issues}


class Ledger:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.tech = self.root / "technical" / "templatemails"
        self.tech.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.tech / "templatemails.sqlite3", timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS settings(id TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE IF NOT EXISTS versions(version TEXT PRIMARY KEY,rid TEXT,address TEXT,thread TEXT,event TEXT,at TEXT,current INTEGER,body TEXT,packet TEXT,review TEXT);
        CREATE INDEX IF NOT EXISTS lookup ON versions(address,current);
        CREATE TABLE IF NOT EXISTS history(seq INTEGER PRIMARY KEY,at TEXT,rid TEXT,event_id TEXT,kind TEXT,detail TEXT,UNIQUE(rid,event_id));
        CREATE TABLE IF NOT EXISTS blocks(k TEXT PRIMARY KEY,reason TEXT);
        CREATE TABLE IF NOT EXISTS approvals(version TEXT,action TEXT,payload TEXT,PRIMARY KEY(version,action));
        CREATE TABLE IF NOT EXISTS operations(version TEXT,action TEXT,state TEXT,stamp TEXT,receipt TEXT,PRIMARY KEY(version,action));
        CREATE TABLE IF NOT EXISTS outcomes(version TEXT,day TEXT,payload TEXT,PRIMARY KEY(version,day));
        CREATE TABLE IF NOT EXISTS changes(at TEXT,kind TEXT,detail TEXT);
        """)

    def log(self, kind, detail):
        self.db.execute(
            "INSERT INTO changes VALUES(?,?,?)", (utc().isoformat(), kind, detail)
        )

    def block(self, address, reason):
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO blocks VALUES(?,?)",
                (address.strip().casefold(), reason),
            )
            self.log("STOP", address)

    def interrupt(self, rid, reason):
        """Invalidate pending work as soon as a reply or change is observed."""
        with self.db:
            if not self.db.execute(
                "UPDATE versions SET current=0 WHERE rid=? AND current=1", (rid,)
            ).rowcount:
                raise ValueError("No active version for this recipient")
            self.log("RECHECK", encode([rid, reason]))
            return [
                dict(row)
                for row in self.db.execute(
                    "SELECT version,action,state,receipt FROM operations JOIN versions USING(version) WHERE rid=? AND (state='UNKNOWN' OR (action='schedule' AND state='CONFIRMED'))",
                    (rid,),
                )
            ]

    def blocked(self, p):
        return (
            self.db.execute(
                "SELECT 1 FROM blocks WHERE k IN (?,?)",
                (p.recipient.address, p.recipient.id.casefold()),
            ).fetchone()
            is not None
        )

    def icp(self, p):
        if p.icp_batch:
            folder = self.root / "output" / p.icp_batch
            result = lookup(
                folder / "prospects.xlsx",
                p.recipient.id,
                self.root / "technical" / "database" / "icpfinder.sqlite3",
            )
            if result["status"] != "REVIEW_ONLY":
                return result["status"]
            from openpyxl import load_workbook

            w = load_workbook(folder / "prospects.xlsx", read_only=True)
            try:
                rows = w["Prospects"].values
                header = next(rows)
                match = next(
                    dict(zip(header, r))
                    for r in rows
                    if r[header.index("ID")] == p.recipient.id
                )
                if (
                    str(match.get("Email", "")).lower() != p.recipient.address
                    or match.get("Name") != p.recipient.name
                ):
                    return "CONFLICT"
            finally:
                w.close()
        return "OK"

    def window(self, p):
        c = p.conversation
        return suggest(
            c.event,
            c.occurred,
            p.recipient.zone,
            resume=c.resume,
            holidays=c.holidays,
            weekend=c.weekend,
            cadence=p.campaign.cadence,
            suppressed=self.blocked(p),
        )

    def stage(self, p):
        r, c = p.recipient, p.conversation
        if r.suppressed or c.event in STOP:
            self.block(r.address, c.event if not r.suppressed else "suppressed")
            self.block(r.id, "suppressed")
            return {"status": "STOP"}
        if self.blocked(p):
            return {"status": "STOP"}
        src = self.icp(p)
        if src != "OK":
            return {"status": src}
        db = self.db
        raw = encode(p.model_dump(mode="json"))
        v = digest(raw)
        with db:
            db.execute("BEGIN IMMEDIATE")
            identity = encode(
                [
                    p.campaign.id,
                    p.campaign.sender.account,
                    p.campaign.sender.brand,
                    p.campaign.goal,
                    p.campaign.segment,
                    p.campaign.experiment,
                    p.campaign.variable,
                    p.campaign.daily_limit,
                    p.campaign.domain_limit,
                ]
            )
            db.execute(
                "INSERT OR IGNORE INTO settings VALUES('campaign',?)", (identity,)
            )
            if (
                db.execute("SELECT value FROM settings WHERE id='campaign'").fetchone()[
                    0
                ]
                != identity
            ):
                raise ValueError("Campaign or sender mismatch")
            old = db.execute(
                "SELECT * FROM versions WHERE current=1 AND (rid=? OR address=?)",
                (r.id, r.address),
            ).fetchone()
            stamp = c.occurred.astimezone(UTC).isoformat()
            if old and (
                old["address"] != r.address or old["rid"] != r.id or stamp < old["at"]
            ):
                raise ValueError("Identity conflict or outdated event")
            if (
                old
                and Packet.model_validate_json(old["packet"]).icp_batch != p.icp_batch
            ):
                raise ValueError("Reconcile ICPFINDER source before changing batches")
            ev = encode(c.model_dump(mode="json"))
            prior = db.execute(
                "SELECT detail FROM history WHERE rid=? AND event_id=?",
                (r.id, c.event_id),
            ).fetchone()
            if prior and (
                prior[0] != ev
                or (
                    old
                    and Packet.model_validate_json(old["packet"]).conversation.event_id
                    != c.event_id
                )
            ):
                raise ValueError("Conflicting or obsolete event")
            if not old and (
                prior
                or db.execute(
                    "SELECT 1 FROM versions WHERE (rid=? OR address=?) AND (rid!=? OR address!=? OR at>? OR ?='initial')",
                    (r.id, r.address, r.id, r.address, stamp, c.event),
                ).fetchone()
            ):
                raise ValueError("Reconcile prior conversation")
            if (
                old
                and old["version"] != v
                and db.execute(
                    "SELECT 1 FROM versions WHERE version=?", (v,)
                ).fetchone()
            ):
                raise ValueError("Cannot replay an obsolete version")
            if (
                old
                and c.event.startswith("silent-")
                and old["event"] not in ("initial", "silent-after-first")
                and c.event in ("silent-after-first", "silent-after-follow-up")
            ):
                raise ValueError("Do not restart cold follow-ups after a reply")
            if c.event.startswith("silent-") and not prior:
                previous = db.execute(
                    "SELECT kind FROM history WHERE rid=? ORDER BY seq DESC LIMIT 1",
                    (r.id,),
                ).fetchone()
                if previous and (
                    previous[0] == c.event
                    or (c.event == "silent-after-first" and previous[0] != "initial")
                    or (
                        c.event == "silent-after-follow-up"
                        and previous[0] != "silent-after-first"
                    )
                ):
                    raise ValueError("Repeated or out-of-order follow-up")
            if (
                old
                and c.event == "initial"
                and (old["event"] != "initial" or not prior)
            ):
                raise ValueError("Review existing relationship first")
            db.execute(
                "INSERT OR IGNORE INTO history(at,rid,event_id,kind,detail) VALUES(?,?,?,?,?)",
                (stamp, r.id, c.event_id, c.event, ev),
            )
            review = audit(p, db)
            window = self.window(p)
            if not old or old["version"] != v:
                db.execute("UPDATE versions SET current=0 WHERE rid=?", (r.id,))
                db.execute(
                    "INSERT INTO versions VALUES(?,?,?,?,?,?,1,?,?,?)",
                    (
                        v,
                        r.id,
                        r.address,
                        c.thread,
                        c.event,
                        stamp,
                        normalized(p),
                        raw,
                        encode(review),
                    ),
                )
                self.log("STAGED", v)
            return dict(
                version=v,
                arm=variant(p),
                status="REVISION"
                if review["issues"]
                else "USER_REVIEW"
                if window["status"] == "PROPOSED"
                else window["status"],
                window=window,
                **review,
            )

    def current(self, v):
        row = self.db.execute(
            "SELECT packet,review FROM versions WHERE current=1 AND version=?", (v,)
        ).fetchone()
        if not row:
            raise ValueError("Unknown or superseded version")
        p = Packet.model_validate_json(row[0])
        if (
            self.blocked(p)
            or self.icp(p) != "OK"
            or audit(p, self.db)["issues"]
            or json.loads(row[1])["issues"]
        ):
            raise ValueError("Blocked or pending review")
        return p

    def approve(self, a):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            p = self.current(a.version)
            if (
                a.action != "copy"
                and not self.db.execute(
                    "SELECT 1 FROM approvals WHERE version=? AND action='copy'",
                    (a.version,),
                ).fetchone()
            ):
                raise ValueError("Copy approval required")
            if self.window(p)["status"] != "PROPOSED":
                raise ValueError("Review current event first")
            if a.scheduled_for and a.scheduled_for <= utc():
                raise ValueError("Past schedule")
            self.db.execute(
                "INSERT INTO approvals VALUES(?,?,?)",
                (a.version, a.action, a.model_dump_json()),
            )
            self.log("APPROVED", a.version + " " + a.action)

    def reserve(self, v, action, check=None):
        with self.db:
            db = self.db
            db.execute("BEGIN IMMEDIATE")
            p = self.current(v)
            auth = db.execute(
                "SELECT payload FROM approvals WHERE version=? AND action=?",
                (v, action),
            ).fetchone()
            if action == "copy" or not auth:
                raise ValueError("Missing exact action approval")
            if (
                not check
                or check.version != v
                or check.action != action
                or check.scope != json.loads(auth[0])["scope"]
                or check.account != p.campaign.sender.account
                or check.recipient != p.recipient.address
                or check.latest_event != p.conversation.event_id
                or not 0 <= (utc() - check.checked_at).total_seconds() <= 300
                or not all(
                    [
                        check.thread_current,
                        check.no_duplicate,
                        check.exclusions_clear,
                        check.policy_checked,
                        check.assets_checked,
                        check.sender_ready,
                    ]
                )
            ):
                raise ValueError("Missing, mismatched, stale, or failed preflight")
            if db.execute(
                "SELECT 1 FROM operations JOIN versions USING(version) WHERE address=? AND state='UNKNOWN' AND (version!=? OR action!=?)",
                (p.recipient.address, v, action),
            ).fetchone():
                raise ValueError("Resolve uncertain delivery before retrying")
            w = self.window(p)
            if w["status"] != "PROPOSED":
                raise ValueError("Review required")
            when = utc()
            if action == "schedule":
                when = datetime.fromisoformat(json.loads(auth[0])["scheduled_for"])
            if action in ("schedule", "send", "form"):
                if (
                    not datetime.fromisoformat(w["start"])
                    <= when
                    < datetime.fromisoformat(w["end"])
                ):
                    raise ValueError("Outside proposed window")
                zone = ZoneInfo(p.recipient.zone)
                day = when.astimezone(zone).date()
                total = domain = 0
                for addr, at, packet, state in db.execute(
                    "SELECT address,stamp,packet,state FROM operations JOIN versions USING(version) WHERE action IN ('send','schedule','form') AND state!='FAILED'"
                ):
                    if addr == p.recipient.address and (
                        state == "UNKNOWN"
                        or datetime.fromisoformat(at) > utc()
                        or Packet.model_validate_json(packet).conversation.event_id
                        == p.conversation.event_id
                    ):
                        raise ValueError("Reconcile previous operation")
                    if datetime.fromisoformat(at).astimezone(zone).date() == day:
                        total += 1
                        domain += (
                            addr.split("@")[-1] == p.recipient.address.split("@")[-1]
                        )
                if total >= p.campaign.daily_limit or domain >= p.campaign.domain_limit:
                    raise ValueError("Campaign limit reached")
            db.execute(
                "INSERT INTO operations VALUES(?,?,'UNKNOWN',?,NULL)",
                (v, action, when.isoformat()),
            )
            self.log("RESERVED", check.model_dump_json())
            return json.loads(auth[0])

    def confirm(self, v, action, state, receipt):
        if state not in ("CONFIRMED", "FAILED") or not receipt.strip():
            raise ValueError("Provide a verified outcome and reference")
        with self.db:
            if not self.db.execute(
                "UPDATE operations SET state=?,receipt=? WHERE version=? AND action=? AND state='UNKNOWN'",
                (state, receipt, v, action),
            ).rowcount:
                raise ValueError("No pending operation")
            self.log(state, v + " " + action)

    def record(self, m):
        with self.db:
            row = self.db.execute(
                "SELECT address FROM versions WHERE version=?", (m.version,)
            ).fetchone()
            if not row or m.window_end > date.today():
                raise ValueError("Unknown version or future results")
            if m.outcomes & {"opt_out", "complaint"}:
                self.db.execute(
                    "INSERT OR IGNORE INTO blocks VALUES(?,?)",
                    (row[0], "opt-out or complaint"),
                )
            self.db.execute(
                "INSERT INTO outcomes VALUES(?,?,?)",
                (m.version, m.window_end.isoformat(), m.model_dump_json()),
            )
            self.log("MEASURED", m.version)
