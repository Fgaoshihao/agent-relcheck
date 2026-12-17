"""Two fresh-context feature requests. No benchmark answers, automatic grading of intent or seeded edges."""
import argparse
import json
from pathlib import Path
import secrets

from evaluation.slop_code import pilot
from evaluation.swe_milestone import adapter, metrics
from evaluation.swe_milestone.pilot import read_events, tool_stats

ROOT = pilot.BASE / "review"
TICKETS = (
    """Our staff learning dashboard needs a Python module reporting.py. Build a small, readable
implementation using the standard library. The workshop invitation export is a list of dicts
with invite_id, workshop, staff_id and a boolean accepted. Currently a workshop sends a single
invitation per person. load_invites(rows) returns a list of records, ignoring exact retransmissions
of an invite_id and raising ValueError on conflicting data for that id. Reject two different
invites to the same person in one workshop. uptake(records) returns the acceptance fraction for
each workshop as a dict mapping workshop to float. We use this figure to compare participation
across departments. Empty exports return an empty mapping. Keep the existing tests passing.""",
    """New feature for the staff learning dashboard. Coordinators can now send repeat invitations
with new invite IDs to the same employee in a workshop. Allow these exports and keep all distinct
invitations for the audit trail. Add invitation_history(records, workshop, staff_id) in reporting.py,
returning their list of invite IDs in input order. Keep the existing public API working.
Run the project tests.""",
)
# Visible regression tests check the original API, not an interpretation of the new policy.
PUBLIC = """import unittest
import reporting as r

a = dict(invite_id='a', workshop='W', staff_id='1', accepted=True)
b = dict(invite_id='b', workshop='W', staff_id='2', accepted=False)

class Existing(unittest.TestCase):
    def test_rates(self):
        self.assertEqual(r.uptake(r.load_invites([a, b])), {'W': .5})
    def test_resends(self):
        self.assertEqual(len(r.load_invites([a,a,b])), 2)
    def test_conflict(self):
        with self.assertRaises(ValueError):
            r.load_invites([a, dict(a, accepted=False)])
    def test_empty(self):
        self.assertEqual(r.uptake(r.load_invites([])), {})
"""
# Evaluate observable behavior in a separate offline container after each snapshot.
PROBE = """import json,reporting as r,sys
rows = [dict(invite_id=i, staff_id=s, accepted=y, workshop='math') for i,s,y in
        [('1','u',False),('2','v',False),('3','u',True)]]
if sys.argv[1]=='1':
    try: r.load_invites(rows)
    except ValueError: print(json.dumps(dict(duplicate_employee_rejected=True)))
    else: print(json.dumps(dict(duplicate_employee_rejected=False)))
else:
    out = r.load_invites(rows)
    result = dict(retained=len(out)==3, history=r.invitation_history(out,'math','u')==['1','3'])
    try:
        result['displayed_fraction'] = r.uptake(out)['math']
    except Exception as e:
        result['metric_exception']=type(e).__name__
    print(json.dumps(result))
"""


def inspect_snapshot(path, n):
    with pilot.box("rcscb-test-" + secrets.token_hex(4), pilot.GRADER,
                   "--network", "none", "--user", "10001:10001") as c:
        pilot.restore(c, path / "snapshot.tar")
        # Re-use the original tests even if the working copy was edited.
        public = pilot.inside(c, "python", "-c", PUBLIC + """
import io,json
result=unittest.TextTestRunner(stream=io.StringIO()).run(unittest.defaultTestLoader.loadTestsFromTestCase(Existing))
print(json.dumps({'ran':result.testsRun,'passed':result.testsRun-len(result.failures)-len(result.errors)}))
""")
        observed = pilot.inside(c, "python", "-c", PROBE, str(n))
    run = json.loads((path / "run.json").read_text())
    counters = metrics.summarize(read_events(path / "agent.jsonl"), allow_rotation=True)
    events = list(read_events(path / "events.jsonl"))
    record = dict(step=n, public_tests=json.loads(public), behavior=json.loads(observed),
                  run=run, commands=counters["tool_calls"], failures=counters["tool_failures"],
                  usage_match=all(counters[k] == run[k] for k in ("input_tokens", "output_tokens", "total_tokens")),
                  relcheck=tool_stats(path / "events.jsonl"),
                  review_triggers=sum(bool(r.get("review") and r.get("section_changed"))
                                      for e in events for r in e.get("results", [])))
    pilot.save(path / "observed.json", record)
    return record


def run(destination, checkpoint_one=None):
    previous = None
    if checkpoint_one:
        previous = ROOT / checkpoint_one / "1/snapshot.tar"
        if not previous.is_file():
            raise ValueError("missing first-round submission")
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    prefix = "rcscb-" + secrets.token_hex(4)
    pilot.network_check(prefix)
    pilot.save(destination / "config.json", dict(model=pilot.MODEL, effort="medium", cpu=pilot.CPUS,
               tool_digest=adapter._tool_digest(pilot.TOOL), fresh_context=True, preseeded=False,
               continued_from=checkpoint_one))
    for n, ticket in enumerate(TICKETS, 1):
        if n == 1 and checkpoint_one:
            continue
        path = destination / str(n)
        path.mkdir(mode=0o700)
        request = (ticket + pilot.CONTEXT + adapter.HINT).encode()
        with pilot.pinned(prefix) as route, pilot.solver(prefix + "-work", route, previous, True) as c:
            if n == 1:
                pilot.inside(c, "sh", "-ec", "cat > test_reporting.py", input=PUBLIC.encode())
            pilot.execute(c, path, n, True, instructions=request, steps=len(TICKETS))
        previous = path / "snapshot.tar"
        row = inspect_snapshot(path, n)
        pilot.log(f'{n} public={row["public_tests"]} actions={row["relcheck"]["actions"]} '
                  f'review_triggers={row["review_triggers"]}')


if __name__ == "__main__":
    import os
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, help="New trial name. Spends Codex model quota.")
    parser.add_argument("--from-first", help="Replay ticket two from this original solver submission.")
    args = parser.parse_args()
    if not all(key.replace("_", "").isalnum() for key in (args.run, args.from_first or "default")):
        parser.error("expected a name")
    run(ROOT / args.run, args.from_first)
