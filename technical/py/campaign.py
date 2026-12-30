"""Local campaign tools. Commands log decisions, never perform external actions."""

import argparse
import json
from contextlib import closing
from pathlib import Path

from contracts import Approval, Packet, Performance, Preflight
from reports import export
from workflow import Ledger


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    commands = cli.add_subparsers(dest="command", required=True)
    interrupt = commands.add_parser("interrupt")
    interrupt.add_argument("recipient")
    interrupt.add_argument("reason")
    for key, fields in {
        "stage": ["file"],
        "approve": ["file"],
        "record": ["file"],
        "reserve": ["file"],
        "confirm": ["version", "action", "state", "receipt"],
        "block": ["key", "reason"],
        "export": ["batch"],
        "history": ["recipient"],
    }.items():
        sub = commands.add_parser(key)
        for f in fields:
            sub.add_argument(f)
    a = cli.parse_args()
    ledger = Ledger(a.root)
    with closing(ledger.db):
        if a.command in ("stage", "approve", "record"):
            model = {"stage": Packet, "approve": Approval, "record": Performance}[
                a.command
            ]
            obj = model.model_validate_json(Path(a.file).read_bytes())
            result = getattr(ledger, a.command)(obj)
        elif a.command == "interrupt":
            result = ledger.interrupt(a.recipient, a.reason)
        elif a.command == "block":
            result = ledger.block(a.key, a.reason)
        elif a.command == "reserve":
            check = Preflight.model_validate_json(Path(a.file).read_bytes())
            result = ledger.reserve(check.version, check.action, check)
        elif a.command == "confirm":
            result = ledger.confirm(a.version, a.action, a.state, a.receipt)
        elif a.command == "export":
            result = export(ledger, a.batch)
        else:
            result = [
                dict(r)
                for r in ledger.db.execute(
                    "SELECT at,kind,detail FROM history WHERE rid=? ORDER BY seq",
                    (a.recipient,),
                )
            ]
    print(
        json.dumps(
            result if result is not None else {"status": "LOGGED LOCALLY"},
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
