"""Suggest one local review window. Never send or schedule anything."""

import argparse
import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

STOP = {"declined", "unsubscribe", "complaint", "hard-bounce", "closed"}
HOLD = {"unknown", "soft-bounce", "referral", "conflict", "wrong-person"}
DAYS = {
    "initial": 0,
    "silent-after-first": 3,
    "silent-after-follow-up": 5,
    "silent-after-files": 3,
    "silent-after-slots": 2,
    "silent-after-proposal": 3,
    "interested": 0,
    "question": 0,
    "objection": 0,
    "clarify": 0,
    "files-requested": 0,
    "meeting-requested": 0,
    "meeting-confirmed": 0,
    "recap": 0,
    "briefing": 0,
    "kickoff": 0,
}
STATES = STOP | HOLD | DAYS.keys() | {"later", "away"}


def suggest(
    event,
    anchor,
    zone,
    *,
    now=None,
    resume=None,
    holidays=(),
    weekend=(5, 6),
    suppressed=False,
    cadence="standard",
):
    if suppressed or event in STOP:
        return {"status": "STOP", "reason": "suppressed" if suppressed else event}
    if event not in STATES or event in HOLD:
        return {"status": "HOLD", "reason": "Review conversation before proceeding"}
    if event in ("later", "away") and resume is None:
        return {"status": "HOLD", "reason": "Missing requested date or return date"}
    if resume is not None and event not in ("later", "away"):
        return {
            "status": "HOLD",
            "reason": "Only a documented deferral or absence permits a resume date",
        }
    if cadence not in ("standard", "creative"):
        raise ValueError("Unknown cadence")
    delay = DAYS.get(event, 0)
    if cadence == "creative" and event in (
        "silent-after-first",
        "silent-after-follow-up",
    ):
        delay += 1
    if anchor.utcoffset() is None or (now is not None and now.utcoffset() is None):
        raise ValueError("Include a UTC offset in timestamps")
    tz = ZoneInfo(zone)
    here = (now or datetime.now(tz)).astimezone(tz)
    last = anchor.astimezone(tz)
    if event != "initial" and last > here:
        return {"status": "HOLD", "reason": "The event has not happened yet"}
    if not set(range(7)) - set(weekend):
        raise ValueError("At least one workday is required")

    def workday(d):
        return d.weekday() not in weekend and d not in holidays

    def advance(d, n):
        while n or not workday(d):
            d += timedelta(days=1)
            if workday(d) and n:
                n -= 1
        return d

    if resume and resume < last.date():
        return {"status": "HOLD", "reason": "Agreed date precedes the event"}
    due = (
        advance(resume, 1 if event == "away" else 0)
        if resume
        else advance(last.date(), delay)
    )
    earliest = max(last, here)
    if due < earliest.date() and event != "initial":
        return {
            "status": "REVIEW",
            "reason": "Past due. Recheck the thread. Do not stack messages.",
            "original_date": due.isoformat(),
        }
    day = advance(max(due, earliest.date()), 0)
    end_hour = 11 if event == "initial" or event.startswith("silent-") else 17
    if day == earliest.date() and earliest.hour >= end_hour:
        day = advance(day, 1)
    start = max(earliest, datetime.combine(day, time(9), tz))
    end = datetime.combine(day, time(end_hour), tz)
    return {
        "status": "PROPOSED",
        "event": event,
        "zone": zone,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "check": "Recheck replies, exclusions, commitments, and approval before taking action.",
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("event", choices=sorted(STATES))
    cli.add_argument("anchor", type=datetime.fromisoformat)
    cli.add_argument("zone")
    cli.add_argument("--now", type=datetime.fromisoformat)
    cli.add_argument("--resume", type=date.fromisoformat)
    cli.add_argument("--cadence", choices=["standard", "creative"], default="standard")
    cli.add_argument("--holidays", nargs="*", type=date.fromisoformat, default=[])
    cli.add_argument("--weekend", nargs="+", type=int, choices=range(7), default=[5, 6])
    cli.add_argument("--suppressed", action="store_true")
    print(json.dumps(suggest(**vars(cli.parse_args())), indent=2))
