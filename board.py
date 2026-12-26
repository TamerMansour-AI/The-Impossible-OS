"""Replay a local coordination journal. No executors, clocks or external services."""
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
from graphlib import TopologicalSorter
import json
from pathlib import Path


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def words(value):
    return isinstance(value, str) and bool(value.strip())


def amount(value):
    return type(value) is int and value >= 0


def labels(items):
    return (isinstance(items, list) and all(map(words, items))
            and len(items) == len(set(items)))


def fields(record, names):
    require(isinstance(record, dict) and set(record) == set(names.split()),
            "expected fields " + names)


class Board:
    """One in-memory projection. Recreate with replay() for a fresh snapshot."""

    def __init__(self, plan):
        fields(plan, "limit reserve workers tasks")
        self.limit, self.reserve = plan["limit"], plan["reserve"]
        require(amount(self.limit) and amount(self.reserve) and
                self.limit >= self.reserve, "invalid budget")
        self.workers, self.tasks = deepcopy((plan["workers"], plan["tasks"]))
        for group in (self.workers, self.tasks):
            require(isinstance(group, dict) and group and all(map(words, group)),
                    "expected nonempty keyed records")
        for worker in self.workers.values():
            fields(worker, "roles engines available")
            require(labels(worker["roles"]) and labels(worker["engines"]) and
                    type(worker["available"]) is bool, "invalid worker")
        for task in self.tasks.values():
            fields(task, "goal role engines depends cap checks")
            require(words(task["role"]) and words(task["goal"]) and amount(task["cap"])
                    and labels(task["depends"]) and set(task["depends"]) <= self.tasks.keys()
                    and labels(task["checks"]) and task["checks"]
                    and labels(task["engines"]) and task["engines"], "invalid task")
            task.update(state="queued", attempts=[], dissent=[])
        list(TopologicalSorter({k: v["depends"] for k, v in self.tasks.items()}).static_order())
        self.ids = set()
        self.spent = 0
        self.metrics = {}

    @property
    def held(self):
        return sum(t["cap"] for t in self.tasks.values() if t["state"] == "active")

    @property
    def free(self):
        return self.limit - self.reserve - self.spent - self.held

    def options(self, key):
        task = self.tasks[key]
        if task["state"] != "queued":
            return {"reason": task["state"]}
        blocked = [d for d in task["depends"] if self.tasks[d]["state"] != "accepted"]
        if blocked:
            return {"reason": "dependency", "waiting": blocked}
        if task["cap"] > self.free:
            return {"reason": "budget"}
        busy = {t["attempts"][-1]["worker"] for t in self.tasks.values()
                if t["state"] == "active"}
        loads = Counter(a["worker"] for t in self.tasks.values() for a in t["attempts"])
        choices = [{"worker": name, "engine": engine}
                   for engine in task["engines"]
                   for name in sorted(self.workers, key=lambda n: (loads[n], n))
                   if self.workers[name]["available"] and name not in busy
                   and task["role"] in self.workers[name]["roles"]
                   and engine in self.workers[name]["engines"]]
        return {"reason": "ready" if choices else "staff", "choices": choices}

    def record(self, event):
        """Apply one validated event. Caller owns durable storage."""
        e = deepcopy(event)
        require(isinstance(e, dict) and words(e.get("id")) and e["id"] not in self.ids,
                "missing or repeated event id")
        kind = e.get("op")
        if kind == "availability":
            fields(e, "op id worker available")
            require(words(e["worker"]) and e["worker"] in self.workers and
                    type(e["available"]) is bool, "invalid availability")
            self.workers[e["worker"]]["available"] = e["available"]
        elif kind == "observe":
            fields(e, "op id metric value source")
            require(words(e["metric"]) and amount(e["value"]) and words(e["source"]),
                    "invalid observation")
            self.metrics[e["metric"]] = dict(value=e["value"], source=e["source"])
        else:
            require(words(e.get("task")) and e["task"] in self.tasks, "unknown task")
            self._task_event(e, self.tasks[e["task"]])
        self.ids.add(e["id"])

    def _task_event(self, e, t):
        op = e.get("op")
        prefix = "op id task "
        if op == "assign":
            fields(e, prefix + "worker engine")
            require({"worker": e["worker"], "engine": e["engine"]} in
                    self.options(e["task"]).get("choices", []), "assignment blocked")
            t["attempts"].append(e)
            t["state"] = "active"
            return
        if op == "dissent":
            fields(e, prefix + "advisor note")
            require(t["state"] != "accepted" and words(e["advisor"]) and
                    e["advisor"] in self.workers and words(e["note"]), "invalid dissent")
            t["dissent"].append(e)
            return
        require(t["attempts"], "no assignment")
        a = t["attempts"][-1]
        if op in ("receipt", "release"):
            fields(e, prefix + "assignment worker engine cost " +
                   ("evidence" if op == "receipt" else "reason"))
            require(t["state"] == "active" and e["assignment"] == a["id"]
                    and e["worker"] == a["worker"] and e["engine"] == a["engine"],
                    "stale or mismatched assignment")
            require(amount(e["cost"]) and e["cost"] <= t["cap"], "invalid settlement")
            if op == "receipt":
                proof = e["evidence"]
                require(isinstance(proof, dict) and set(proof) == set(t["checks"])
                        and all(map(words, proof.values())), "missing check evidence")
            else:
                require(words(e["reason"]), "release requires reason")
            a["settlement"] = e
            self.spent += e["cost"]
            t["state"] = "review" if op == "receipt" else "queued"
            return
        require(op in ("accept", "revise") and t["state"] == "review", "review unavailable")
        fields(e, prefix + "reviewer receipt note answers")
        actor = e["reviewer"]
        require(words(actor) and actor in self.workers and
                "review" in self.workers[actor]["roles"] and self.workers[actor]["available"]
                and all(actor != old["worker"] for old in t["attempts"]),
                "independent reviewer required")
        require(words(e["note"]) and e["receipt"] == a["settlement"]["id"],
                "decision needs current receipt and rationale")
        require(isinstance(e["answers"], dict) and set(e["answers"]) ==
                {d["id"] for d in t["dissent"]} and all(map(words, e["answers"].values())),
                "answer each advisory note")
        a["decision"] = e
        t["state"] = "accepted" if op == "accept" else "queued"

    def report(self):
        handoffs = []
        remaining = self.free
        taken = set()
        for key, task in self.tasks.items():
            option = self.options(key)
            choice = next((c for c in option.get("choices", []) if c["worker"] not in taken), None)
            if choice and task["cap"] <= remaining:
                taken.add(choice["worker"])
                remaining -= task["cap"]
                handoffs.append(dict(task=key, goal=task["goal"], checks=task["checks"],
                                     inputs={d: self.tasks[d]["attempts"][-1]["settlement"]
                                             for d in task["depends"]},
                                     **choice))
        return deepcopy(dict(tasks=self.tasks, workers=self.workers,
                             routing={k: self.options(k) for k in self.tasks},
                             handoffs=handoffs, events=len(self.ids),
                             accepted=sum(t["state"] == "accepted" for t in self.tasks.values()),
                             budget=dict(limit=self.limit, reserve=self.reserve, held=self.held,
                                         spent=self.spent, free=self.free),
                             metrics={"deliveries": None, "minutes": None, **self.metrics}))


def replay(plan, events=()):
    board = Board(plan)
    for i, event in enumerate(events, 1):
        try:
            board.record(event)
        except ValueError as exc:
            raise ValueError(f"event {i}: {exc}") from exc
    return board


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("journals", type=Path, nargs="*", help="ordered JSON arrays")
    parser.add_argument("--out", type=Path, help="new snapshot file")
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    try:
        events = []
        for path in args.journals:
            batch = load(path)
            require(isinstance(batch, list), "expected an array of events")
            events.extend(batch)
        report = replay(load(args.plan), events).report()
        if args.summary:
            report = {k: v for k, v in report.items() if k not in ("tasks", "workers")}
        data = json.dumps(report, indent=2)
        if args.out:
            with args.out.open("x", encoding="utf-8") as out:
                out.write(data + "\n")
        else:
            print(data)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
