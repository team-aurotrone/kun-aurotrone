"""KUN command line: one binary that runs, inspects and drives the agent.

  kun status                       what the agent sees right now
  kun task add "title" [--due]     file a task (flags near-duplicates)
  kun task list                    open tasks
  kun task note <id> "text"        append a ledger note
  kun task done <id> "evidence"    close a task with its evidence
  kun sched every <name> <sec> <action>   recurring job
  kun sched list                   every schedule with status
  kun ask <action> [k=v ...]       run an action through the gate
  kun approve <request_id>         approve a pending ask
  kun deny <request_id>            deny a pending ask
  kun remember "text"              save a durable fact
  kun audit verify                 re-verify the hash chain
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .agent import KunAgent


def _kv(pairs: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for pair in pairs:
        if "=" in pair:
            k, v = pair.split("=", 1)
            out[k] = v
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kun", description="KUN agent CLI")
    parser.add_argument("--workdir", default=".", help="directory holding KUN state")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status")

    task = sub.add_parser("task")
    tsub = task.add_subparsers(dest="tcmd", required=True)
    tadd = tsub.add_parser("add")
    tadd.add_argument("title")
    tadd.add_argument("--due", type=float, default=None)
    tlist = tsub.add_parser("list")
    tnote = tsub.add_parser("note")
    tnote.add_argument("task_id")
    tnote.add_argument("text")
    tdone = tsub.add_parser("done")
    tdone.add_argument("task_id")
    tdone.add_argument("evidence", nargs="?", default="")

    sched = sub.add_parser("sched")
    ssub = sched.add_subparsers(dest="scmd", required=True)
    severy = ssub.add_parser("every")
    severy.add_argument("name")
    severy.add_argument("seconds", type=float)
    severy.add_argument("action")
    slist = ssub.add_parser("list")

    ask = sub.add_parser("ask")
    ask.add_argument("action")
    ask.add_argument("detail", nargs="*", default=[])

    approve = sub.add_parser("approve")
    approve.add_argument("request_id")
    deny = sub.add_parser("deny")
    deny.add_argument("request_id")

    remember = sub.add_parser("remember")
    remember.add_argument("text")

    audit = sub.add_parser("audit")
    asub = audit.add_subparsers(dest="acmd", required=True)
    asub.add_parser("verify")

    args = parser.parse_args(argv)
    agent = KunAgent(workdir=args.workdir)

    def out(payload: Any) -> None:
        print(json.dumps(payload, ensure_ascii=False, indent=1, default=str))

    if args.cmd == "status":
        out(agent.status())
    elif args.cmd == "task":
        if args.tcmd == "add":
            res = agent.file_task(args.title, due=args.due)
            out({"filed": res["task"].id, "similar_open_tasks": res["similar_open_tasks"]})
        elif args.tcmd == "list":
            out([t.summary() for t in agent.ledger.open_tasks()])
        elif args.tcmd == "note":
            t = agent.ledger.note(args.task_id, args.text)
            out({"task": t.id, "notes": len(t.notes)})
        elif args.tcmd == "done":
            t = agent.complete_task(args.task_id, args.evidence or "closed via cli")
            out(t)
    elif args.cmd == "sched":
        if args.scmd == "every":
            out(agent.schedule_every(args.name, args.seconds, args.action))
        elif args.scmd == "list":
            out(agent.scheduler.list_all())
    elif args.cmd == "ask":
        out(agent.ask(args.action, detail=_kv(args.detail)))
    elif args.cmd == "approve":
        out(agent.decide(args.request_id, True))
    elif args.cmd == "deny":
        out(agent.decide(args.request_id, False))
    elif args.cmd == "remember":
        out(agent.memory.remember(args.text))
    elif args.cmd == "audit":
        if args.acmd == "verify":
            ok, bad = agent.audit.verify()
            out({"ok": ok, "first_bad_seq": bad, **agent.audit.stats()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
