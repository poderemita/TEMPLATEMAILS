"""Create checked review snapshots and recipient-level cohort metrics."""

import json
import re
import tempfile
from collections import defaultdict
from datetime import date
from pathlib import Path

from contracts import ID, Packet
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from pydantic import TypeAdapter
from workflow import audit, variant


def metrics(db):
    groups = defaultdict(lambda: defaultdict(set))
    measured = defaultdict(lambda: defaultdict(set))
    lessons = []
    for raw, day, data in db.execute(
        "SELECT packet,day,payload FROM outcomes JOIN versions USING(version)"
    ):
        p = Packet.model_validate_json(raw)
        c = p.campaign
        key = (
            day,
            c.sender.brand,
            c.segment,
            c.language,
            c.experiment or "None",
            c.variable or "None",
            variant(p),
            p.strategy.angle,
        )
        result = json.loads(data)
        groups[key][p.recipient.address].update(result["outcomes"])
        measured[key][p.recipient.address].update(
            result.get("measured", []) + result["outcomes"]
        )
        if result.get("correction"):
            lessons.append((day, c.sender.brand, result["correction"]))
    rows = []
    for key, by_address in groups.items():

        def count(event, cohort=by_address):
            return sum(event in values for values in cohort.values())

        sent, delivered = count("sent"), count("delivered")
        complete = all(
            "delivered" in measured[key][a]
            for a, values in by_address.items()
            if "sent" in values
        )
        row = list(key) + [sent, delivered if complete else "N/A"]
        for event in (
            "delivered",
            "bounce",
            "human_reply",
            "positive",
            "qualified",
            "unique_click",
            "meeting",
            "proposal",
            "conversion",
            "opt_out",
            "complaint",
        ):
            base = sent if event in ("delivered", "bounce") else delivered
            denom = "sent" if event in ("delivered", "bounce") else "delivered"
            known = all(
                event in measured[key][a]
                for a, values in by_address.items()
                if denom in values
            )
            row.append(
                round(100 * count(event) / base, 2)
                if base and known and (denom == "sent" or complete)
                else "N/A"
            )
        rows.append(row)
    return rows, lessons


def workbook(path, tabs):
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in tabs.items():
        ws = wb.create_sheet(name)
        ws.freeze_panes = "B2"
        ws.sheet_view.showGridLines = False
        for i, row in enumerate(rows, 1):
            height = 24
            for j, x in enumerate(row, 1):
                if isinstance(x, str) and len(x) > 32767:
                    raise ValueError("Cell too long")
                cell = ws.cell(i, j, x)
                if isinstance(x, str):
                    cell.data_type = "s"
                width = 44 if j > 1 else 26
                ws.column_dimensions[cell.column_letter].width = width
                cell.fill = PatternFill(
                    "solid",
                    fgColor="103163"
                    if i == 1
                    else "E8F4FA"
                    if i % 2 == 0
                    else "FFFFFF",
                )
                cell.font = Font(
                    name="Calibri", color="FFFFFF" if i == 1 else "102340", bold=i == 1
                )
                cell.alignment = Alignment(wrap_text=True, vertical="center")
                height = max(
                    height,
                    17 * sum(1 + len(s) // (width - 5) for s in str(x).splitlines())
                    + 10,
                )
            ws.row_dimensions[i].height = min(400, height)
        ws.auto_filter.ref = ws.dimensions
    wb.save(path)
    check = load_workbook(path)
    try:
        if check.sheetnames != list(tabs):
            raise ValueError("Worksheet mismatch")
        for name, rows in tabs.items():
            ws = check[name]
            if len(rows) != ws.max_row or not ws.auto_filter.ref:
                raise ValueError("Row mismatch")
            for row, cells in zip(rows, ws.rows):
                for v, cell in zip(row, cells):
                    if cell.data_type == "f" or cell.value != v:
                        raise ValueError("Unsafe or changed cell")
    finally:
        check.close()


def plain(s):
    return re.sub(r"([\\\[\]()<>*_#|!])", r"\\\1", str(s))


def export(ledger, batch):
    TypeAdapter(ID).validate_python(batch)
    db = ledger.db
    out = ledger.root / "output" / "templatemails" / batch
    if out.exists():
        raise FileExistsError(out)
    rates, lessons = metrics(db)
    tabs = {
        "Dashboard": [["Metric", "Value"]],
        "Recipients": [["ID", "Name", "Company", "Language", "Thread", "Event"]],
        "Research": [["ID", "Fact", "Source", "Checked", "Relevance /100"]],
        "Strategy": [["ID", "Angle", "Why", "Alternative", "Hypothesis", "Variant"]],
        "Subject Lines": [["ID", "Preferred", "Alternative", "Why"]],
        "Initial Outreach": [["ID", "Body", "Signature", "CTA"]],
        "Follow-ups": [["ID", "Condition", "Timing", "Cancel if", "Conditional copy"]],
        "Conversation Status": [["ID", "Stage", "Summary", "Commitment", "Next reply"]],
        "Schedule": [["ID", "Status", "Local start", "Local end", "Zone", "Reason"]],
        "Approvals": [["ID", "Version", "Action", "Operation"]],
        "Performance": [
            [
                "Window end",
                "Brand",
                "Segment",
                "Language",
                "Experiment",
                "Variable",
                "Arm",
                "Angle",
                "Sent",
                "Delivered",
                "Delivery %",
                "Bounce %",
                "Human reply %",
                "Positive %",
                "Qualified %",
                "Unique CTR %",
                "Meetings %",
                "Proposals %",
                "Conversions %",
                "Opt-outs %",
                "Complaints %",
            ],
            *rates,
        ],
        "Quality": [["ID", "Score /100", "Status", "Issues"]],
    }
    packets = {}
    blocked = 0
    for v, raw in db.execute(
        "SELECT version,packet FROM versions WHERE current=1 ORDER BY rid"
    ):
        p = Packet.model_validate_json(raw)
        if ledger.blocked(p) or ledger.icp(p) != "OK":
            blocked += 1
            continue
        r, m, c, s = p.recipient, p.message, p.conversation, p.strategy
        q = audit(p, db)
        w = ledger.window(p)
        if w["status"] != "PROPOSED":
            q["issues"].append(w["status"])
        status = "REVISION" if q["issues"] else "REVIEW ONLY"
        k = r.id
        tabs["Recipients"].append(
            [k, r.name, r.company, p.campaign.language, c.thread, c.event]
        )
        for e, n in zip(p.evidence, q["observations"]):
            tabs["Research"].append([k, e.fact, e.source, e.checked_on.isoformat(), n])
        tabs["Strategy"].append(
            [k, s.angle, s.rationale, s.alternative, s.hypothesis, variant(p)]
        )
        tabs["Subject Lines"].append(
            [
                k,
                m.subject,
                m.alternate_subject or "Existing thread",
                s.subject_rationale,
            ]
        )
        if c.event == "initial":
            tabs["Initial Outreach"].append(
                [k, m.body, p.campaign.sender.signature, m.cta]
            )
        for f in p.sequence:
            tabs["Follow-ups"].append([k, f.trigger, f.timing, f.cancel_if, f.draft])
        tabs["Conversation Status"].append(
            [
                k,
                c.event,
                c.summary,
                c.commitment or "None",
                m.body if c.event != "initial" else "See initial outreach",
            ]
        )
        tabs["Schedule"].append(
            [
                k,
                w["status"],
                w.get("start", "—"),
                w.get("end", "—"),
                r.zone,
                w.get("reason", "Check current thread"),
            ]
        )
        actions = list(
            db.execute(
                "SELECT action,coalesce(state,'Not executed') FROM approvals LEFT JOIN operations USING(version,action) WHERE version=?",
                (v,),
            )
        )
        for action, state in actions or [("Pending", "No authorization")]:
            tabs["Approvals"].append([k, v, action, state])
        tabs["Quality"].append(
            [
                k,
                q["score"],
                status,
                ", ".join(q["issues"]) or "Check source claims manually",
            ]
        )
        packets[v] = [
            f"# {plain(r.name)} · {status}",
            "Internal review only. Never forward this file.",
            plain(f"{p.campaign.goal} · {p.campaign.language} · {c.event}"),
            "## Editorial decision",
            plain(s.rationale),
            "Alternative — " + plain(s.alternative),
            "Hypothesis — " + plain(s.hypothesis),
            "## Evidence",
            *[plain(f"{e.fact} — {e.source} ({e.checked_on})") for e in p.evidence],
            "## Subject",
            plain(m.subject),
            plain("Alternative — " + m.alternate_subject)
            if m.alternate_subject
            else "Keep the existing thread.",
            plain(s.subject_rationale),
            "## Draft",
            plain(m.body),
            plain(p.campaign.sender.signature),
            "## Review and timing",
            plain(", ".join(q["issues"]) or "Pending user review"),
            plain(
                f"{w.get('start', '')} {w.get('end', '')} {r.zone} {w.get('reason', 'Recheck replies before acting.')}"
            ),
            "## Conditional follow-ups",
            *[
                plain(
                    f.trigger
                    + " — "
                    + f.timing
                    + " — Cancel if "
                    + f.cancel_if
                    + "\n\n"
                    + f.draft
                )
                for f in p.sequence
            ],
        ]
    tabs["Dashboard"].extend(
        [
            ["Review packets", len(packets)],
            ["Excluded or held", blocked],
            ["Date", date.today().isoformat()],
            ["Revisions", sum(r[2] == "REVISION" for r in tabs["Quality"][1:])],
        ]
    )
    approved = {
        r[0] for r in db.execute("SELECT version FROM approvals WHERE action='copy'")
    }
    revised = {
        v
        for v, payload in db.execute("SELECT version,payload FROM outcomes")
        if "revision" in json.loads(payload)["outcomes"]
    }
    reviewed = len(approved | revised)
    tabs["Dashboard"].extend(
        [
            ["Versions with review decisions", reviewed],
            [
                "Copy approval %",
                round(100 * len(approved) / reviewed, 2) if reviewed else "N/A",
            ],
            [
                "Revision request %",
                round(100 * len(revised) / reviewed, 2) if reviewed else "N/A",
            ],
        ]
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / "review"
        (stage / "recipients").mkdir(parents=True)
        for v, lines in packets.items():
            (stage / "recipients" / (v + ".md")).write_text(
                "\n\n".join(lines), encoding="utf8"
            )
        workbook(stage / "outreach-sequence.xlsx", tabs)
        workbook(stage / "follow-up-calendar.xlsx", {"Schedule": tabs["Schedule"]})
        for name, tab in [
            ("campaign-overview", "Dashboard"),
            ("outreach-strategy", "Strategy"),
            ("approval-review", "Approvals"),
        ]:
            (stage / (name + ".md")).write_text(
                "# "
                + tab
                + "\n\nInternal review only. No actions scheduled by this export.\n\n"
                + "\n\n".join(" · ".join(map(plain, row)) for row in tabs[tab]),
                encoding="utf8",
            )
        stage.rename(out)
    (ledger.tech / "performance-notes.md").write_text(
        "# Observations for review\n\n"
        + "\n\n".join(" · ".join(map(plain, l)) for l in lessons),
        encoding="utf8",
    )
    return str(out)
