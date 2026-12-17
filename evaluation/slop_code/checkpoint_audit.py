"""Re-score successive saved migration_tool.py versions offline, without contacting a solver."""
from datetime import datetime
from hashlib import sha1
import io
import json
import math
from pathlib import Path
import re
import secrets
import tarfile
from tempfile import TemporaryDirectory
import zlib

from . import pilot


def _read(archive, name):
    member = archive.getmember(name)
    if not member.isfile() or member.size > 1_000_000:
        raise ValueError("expected a small regular file")
    return archive.extractfile(member).read()


def _window(event):
    # Git timestamps in tar have second precision. The CLI records completion,
    # so a short check can start in the preceding second.
    end = datetime.fromisoformat(event["time"]).timestamp()
    elapsed = event.get("elapsed_ms", 0)
    if type(elapsed) not in (int, float) or not 0 <= elapsed < math.inf:
        raise ValueError("invalid CLI duration")
    return math.floor(end - elapsed / 1000), math.floor(end)


def versions(directory, *, changed_only=False, include_create=False, endpoints=False,
             include_submission=False):
    """Require one source blob per recorded, non-overlapping CLI interval."""
    events = map(json.loads, (directory / "events.jsonl").read_bytes().splitlines())
    actions = {"check", "create"} if include_create else {"check"}
    if changed_only:
        # A read-only review of the previous checkpoint need not write a new Git blob.
        events = (e for e in events if any(r.get("section_changed") for r in e.get("results", [])))
    times = [_window(e) for e in events if e["action"] in actions and e.get("exit_code") == 0]
    if len(times) < 2 or any(a[1] >= b[0] for a, b in zip(times, times[1:])):
        raise ValueError("need separate check timestamps")
    if endpoints:
        times = [times[0], times[-1]]
    with tarfile.open(directory / "snapshot.tar") as archive:
        source = _read(archive, "./migration_tool.py")
        requirements = _read(archive, "./requirements.txt")
        if any(s.strip() and not s.lstrip().startswith(b"#") for s in requirements.splitlines()):
            raise ValueError("only standard-library submissions supported")
        blobs = {}
        for member in archive:
            match = re.fullmatch(r"\./\.git/objects/([a-f0-9]{2})/([a-f0-9]{38})", member.name)
            when = int(member.mtime)
            if not match:
                continue
            interval = next((w for w in times if w[0] <= when <= w[1]), None)
            if interval is None:
                continue
            decoder = zlib.decompressobj()
            raw = decoder.decompress(_read(archive, member.name), 1_000_000)
            if not decoder.eof or sha1(raw).hexdigest() != "".join(match.groups()):
                raise ValueError("invalid or oversized Git object")
            header, _, body = raw.partition(b"\0")
            if header != f"blob {len(body)}".encode() or b"sqlite3" not in body or b"def " not in body:
                continue
            if interval in blobs:
                raise ValueError("ambiguous source at check")
            blobs[interval] = (sha1(raw).hexdigest(), body)
        if set(blobs) != set(times):
            raise ValueError("missing source at check")
        saved = [blobs[t] for t in times]
        if saved[-1][1] != source:
            if not include_submission:
                raise ValueError("last recorded check differs from submission")
            # Preserve every measured version. Label an unchecked final edit
            # separately so it can never be credited to the last check.
            saved.append(("submission", source))
    return saved


def _score(code, step):
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        with tarfile.open(folder / "snapshot.tar", "w") as out:
            member = tarfile.TarInfo("./migration_tool.py")
            member.size = len(code)
            out.addfile(member, io.BytesIO(code))
        pilot.grade("rcscb-audit-" + secrets.token_hex(4), folder, step,
                    problem=pilot.BASE / "problems/database_migration")
        return json.loads((folder / "grade.json").read_bytes())


def audit(directory, step, *, changed_only=False, include_create=False, endpoints=False,
          include_submission=False):
    saved = versions(directory, changed_only=changed_only, include_create=include_create,
                     endpoints=endpoints, include_submission=include_submission)
    final = json.loads((directory / "grade.json").read_bytes())
    if include_create and step >= 3:
        def cases(n, group):
            result = json.loads((directory.parent / str(n) / "grade.json").read_bytes())
            return set(result["case_ids"][group])
        regressed = cases(step - 2, "passed") & cases(step - 1, "failed")
    else:
        regressed = None
    previous = first = None
    records = []
    for oid, code in saved:
        try:
            compile(code, "migration_tool.py", "exec")
            valid = True
        except SyntaxError:
            valid = False
        grade = _score(code, step)
        passed = set(grade["case_ids"]["passed"])
        if first is None:
            first = passed
        records.append(dict(blob=oid[:12], syntax_valid=valid, total=grade["total"],
                            gained=len(passed - previous) if previous is not None else None,
                            lost=len(previous - passed) if previous is not None else None))
        if regressed is not None:
            records[-1]["prior_regressions_passing"] = len(regressed & passed)
        previous = passed
    if grade["case_ids"] != final["case_ids"]:
        raise ValueError("independent final replay diverged from actual grade")
    return dict(checkpoint=step, replays=records, final_matches=True,
                gained_from_first=len(previous - first), lost_from_first=len(first - previous))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--include-submission", action="store_true",
                        help="Replay a changed final submission as a separate, unchecked version.")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--changed-only", type=int, nargs="+", choices=range(1, 6),
                           help="Print scores for checks with changed sections.")
    selection.add_argument("--include-create", type=int, nargs="+", choices=range(1, 6),
                           help="Print scores for successful creates and checks.")
    selection.add_argument("--endpoints", type=int, nargs="+", choices=range(1, 6),
                           help="Print scores for first and last successful checks only.")
    args = parser.parse_args()
    if json.loads((args.root / "manifest.json").read_bytes())["problem"] != "database_migration":
        parser.error("expected database_migration trial")
    steps = args.changed_only or args.include_create or args.endpoints
    if steps:
        data = [audit(args.root / "relcheck" / str(n), n, changed_only=bool(args.changed_only),
                      include_create=bool(args.include_create), endpoints=bool(args.endpoints),
                      include_submission=args.include_submission)
                for n in steps]
        print(json.dumps(data, indent=2))
    else:
        data = [audit(args.root / "relcheck" / str(n), n, include_submission=args.include_submission)
                for n in (3, 4, 5)]
        pilot.save(args.root / "offline_audit.json", data)
