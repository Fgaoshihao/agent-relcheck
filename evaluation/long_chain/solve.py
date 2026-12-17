"""Drive one issue or feedback phase using the same action protocol for both arms."""
import hashlib
import sys

from .actions import apply_edits, parse_action
from .model import CONF, call, read, write
from .work import files, prepare, prompt, public


MAX_IDENTICAL_FAILURES = 3


def _reject(state, answer, exc):
    message = str(exc)
    identity = answer.strip() if isinstance(answer, str) else answer
    digest = hashlib.sha256(repr((identity, message)).encode("utf-8")).hexdigest()
    state["rejected_actions"] += 1
    if state.get("last_failure") == digest:
        state["repeated_failures"] += 1
        state["failure_streak"] += 1
        state["operations"].append(["repeated_failure", state["failure_streak"]])
    else:
        state["last_failure"] = digest
        state["failure_streak"] = 1
    feedback = "Action rejected. " + message[:400]
    if state["failure_streak"] >= MAX_IDENTICAL_FAILURES:
        state["stopped"] = "repeated_failure"
    elif state["failure_streak"] > 1:
        feedback += " This same action failed again. Change it or finish. Another identical failure stops this phase."
    state["operations"].append(["error", feedback])
    return feedback


def _execute(root, key, state, action, remaining, correcting=False):
    if "read" in action:
        if correcting:
            raise ValueError("A one-shot correction cannot request additional files.")
        names = action["read"]
        if len(names) > remaining:
            raise ValueError("Request fewer files to fit the remaining operations.")
        catalog = files(root)
        for name in names:
            if name not in catalog:
                raise ValueError(f"{name} is unavailable. Use only listed files.")
        state["used"] += len(names)
        state["operations"].append(["read", names])
        return "\n".join("--- " + name + "\n" + catalog[name].read_bytes().decode("utf-8") for name in names)
    if "edits" in action:
        edits = action["edits"]
        if len(edits) + 1 > remaining:
            raise ValueError("Reserve one operation for public tests. Reduce the batch or finish.")
        state["used"] += len(edits)
        state["operations"].append(["edits", len(edits)])
        originals = apply_edits(root, edits)
        state["used"] += 1
        state["operations"].append(["public_tests", 1])
        passed = False
        try:
            passed, report = public(root, f"{key}-{state['turns']}")
        finally:
            if correcting and not passed:
                for name, original in originals.items():
                    if original is None:
                        (root / name).unlink(missing_ok=True)
                    else:
                        (root / name).write_bytes(original.encode("utf-8"))
                state["operations"].append(["rollback", len(originals)])
                state["stopped"] = "public_test_failure"
        if passed and (correcting or action.get("finish")):
            state.update(finished=True, summary="Final edits passed public tests.")
        return "Public tests:\n" + report
    state.update(finished=True, summary=action["summary"])
    return ""


def solve(arm, step, repair=None):
    root = prepare(arm)
    cfg = read(CONF)
    key = str(step) + ("r" if repair else "")
    path = root.parent / (key + ".state.json")
    if path.exists():
        state = read(path)
    else:
        message = repair if repair else prompt(root, step, arm)
        state = dict(used=0, turns=0, operations=[], finished=False, summary=None, next=message)
    for field in ("repaired_actions", "rejected_actions", "repeated_failures"):
        state.setdefault(field, 0)
    if not path.exists():
        write(path, state)

    turns = 1 if repair else cfg["max_turns_per_issue"]
    operations = cfg["max_actions_per_issue"]
    while (not state["finished"] and state.get("stopped") != "repeated_failure"
           and state["turns"] < turns and state["used"] < operations):
        kind = "repair" if repair else ("solve" if not state["turns"] else "followup")
        try:
            answer = call(arm, step, kind, state["next"])
        except RuntimeError as exc:
            if str(exc) != "budget stop":
                raise
            state["stopped"] = "budget"
            write(path, state)
            break

        state["turns"] += 1
        try:
            action, repaired = parse_action(answer, require_relation=False)
            if repaired:
                state["repaired_actions"] += 1
                state["operations"].append(["repaired_suffix", 1])
            feedback = _execute(root, key, state, action, operations - state["used"], correcting=bool(repair))
        except (ValueError, SyntaxError) as exc:
            feedback = _reject(state, answer, exc)
        else:
            state.pop("last_failure", None)
            state.pop("failure_streak", None)
        reminder = "Use done or a final edit now. " if state["turns"] >= turns - 1 else ""
        state["next"] = "" if repair or state["finished"] else (
            f"{feedback}\n{reminder}Respond with one JSON action. "
            f"Remaining operations: {operations - state['used']}."
        )
        write(path, state)
    print("solved", arm, step, state["operations"], state["finished"], flush=True)
    return state


if __name__ == "__main__":
    solve(sys.argv[1], int(sys.argv[2]))
