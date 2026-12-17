"""Post-hoc control. Check whether the four initial tests distinguish two interpretations."""
import json
import secrets

from evaluation.slop_code import pilot
from .pilot import PROBE, PUBLIC, ROOT

COUNTS = """
def by_person(records):
    people = {}
    for row in records:
        group = people.setdefault(row['workshop'], {})
        person = row['staff_id']
        group[person] = group.get(person, False) or row['accepted']
    return {key: sum(values.values()) / len(values) for key, values in people.items()}
"""

TEST_CODE = """
import io
suite = unittest.defaultTestLoader.loadTestsFromTestCase(Existing)
ran = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
print(json.dumps(dict(ran=ran.testsRun,passed=ran.testsRun-len(ran.failures)-len(ran.errors))))
"""


def compare(archive):
    results = {}
    # The alternative only lives in the grading Python process. Do not change the submission.
    with pilot.box("rcscb-control-" + secrets.token_hex(4), pilot.GRADER, "--network", "none",
                   "--user", "10001:10001") as container:
        pilot.restore(container, archive)
        for name, override in [("as_submitted", ""), ("per_person", "r.uptake = by_person\n")]:
            code = ("import json, reporting as r\n" + COUNTS + override + PUBLIC + TEST_CODE + PROBE)
            tests, observation = pilot.inside(container, "python", "-c", code, "2").splitlines()
            results[name] = dict(public_tests=json.loads(tests), observation=json.loads(observation))
    return results


if __name__ == "__main__":
    dest = ROOT / "uptake_followup"
    results = compare(dest / "2/snapshot.tar")
    pilot.save(dest / "interpretations.json", results)
    print(json.dumps(results))
