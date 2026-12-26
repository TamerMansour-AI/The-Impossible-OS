# The Impossible OS

An offline Python library and command-line tool for coordinating work across agents and human reviewers. Give it a plan and an ordered journal of decisions. It reconstructs the budget, checks receipts and proposes who can take each ready task. Every decision stays in ordinary JSON.

## Run the sample

Use Python 3.10 or newer in this directory. The code uses only the standard library. On systems where Python is called `python3` or `py`, substitute that command.

~~~sh
python -B board.py plan.json --summary
python -B board.py plan.json journal.json --summary
python -B board.py plan.json journal.json finish.json --summary
python -B board.py plan.json journal.json --out snapshot.json
python -B -m unittest -v
~~~

The synthetic example starts with an audit and a dependent writing task. The first worker stops early. A second worker finishes the count by hand. A reviewer raises a concern about returns, then accepts the gross count with a limitation. Compare the three snapshots.

| Input | Accepted | Spent | Free | Suggested handoff |
| --- | ---: | ---: | ---: | --- |
| Plan | 0 | 0 | 9 | Audit with w1 |
| Add journal | 1 | 3 | 6 | Brief with w2, including the audit evidence |
| Add finish | 2 | 4 | 5 | None |

The protected reserve remains 3 units. Deliveries are observed as zero. Minutes remain unknown (`null`). Acceptance never creates a delivery observation.

## Use as a library

~~~python
from pathlib import Path
from board import load, replay

board = replay(load(Path("plan.json")), load(Path("journal.json")))
proposal = board.report()["handoffs"][0]
print(proposal["goal"], proposal["inputs"]["audit"]["evidence"])
for event in load(Path("finish.json")):
    board.record(event)
print(board.report()["budget"])
~~~

## Adapt the plan

Copy [plan.json](plan.json) and keep it fixed for a given journal. Worker IDs map to roles, supported engine labels and a Boolean availability flag. A task needs a goal, role, ordered engine preferences, dependency IDs, an integer cap per attempt and named acceptance checks. Empty dependencies are allowed. Cycles and unknown dependencies fail validation.

Routing prefers the first supported engine, then the fewest prior assignments, then worker ID. Each worker can hold one active assignment. The report lists all individually valid choices under `routing`. The suggested `handoffs` form one feasible batch in plan order with distinct workers and a shared budget. This greedy policy can leave work waiting. Select a different valid pairing with an explicit assignment if needed.

## Record decisions

Create new UTF-8 JSON arrays like [journal.json](journal.json) and [finish.json](finish.json). Supply the arrays in order after the plan. Each event requires a unique string `id` and an `op`. Task operations include `task`. Field sets are strict.

| Operation | Additional fields | Effect |
| --- | --- | --- |
| assign | worker, engine | Hold the task cap until settlement |
| availability | worker, available | Change future routing without releasing active work. Omit task |
| release | assignment, worker, engine, cost, reason | Settle a stopped attempt and requeue it |
| receipt | assignment, worker, engine, cost, evidence | Settle the current attempt and request review. Evidence maps every check to nonblank text |
| dissent | advisor, note | Record a concern before acceptance |
| accept or revise | reviewer, receipt, note, answers | Address each dissent ID in answers, using an empty object if none. Accept to unblock dependents or revise to requeue |
| observe | metric, value, source | Record the latest nonnegative integer observation. Omit task |

Use the assignment event ID and receipt event ID for references. Reviewers need the review role, current availability and no prior execution attempt on that task. Review is a decision, so it does not reserve an execution slot. Only known costs in whole units from zero through the cap are accepted. If actual cost is unknown or exceeds the cap, keep the reservation and reconcile outside the tool. Never enter an estimated zero to release it.

## Storage and trust

Use one trusted journal editor. Validate each new batch before keeping it. An invalid journal stops replay with an error. To reconstruct an earlier snapshot, replay the original plan with the earlier journal prefix. A snapshot is an export. Keep the plan and journals as source records. The export command refuses to overwrite files. A summary still includes upstream evidence, so review it before sharing.

This tool records assertions supplied by the operator. It checks their structure and sequence. It cannot authenticate identities, verify evidence content, enforce external spending or detect edits to prior files. Engine names are labels. No agent is invoked, no work is sent and no background process runs.

## Contributing

Reproduce the issue with a small fictional plan and journal. Include the Python version, the expected handoff and the actual decision. For a change, add a regression test and run the full suite locally. Keep customer records and real credentials out of issues, fixtures and snapshots.

## License

[MIT](LICENSE). This repository contains the standalone coordination engine and synthetic examples. Studio assets, private workspaces and external services are outside this distribution.
