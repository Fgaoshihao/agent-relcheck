"""Post-hoc, offline diagnostic only. No official fixtures, solver access, or score changes."""
import argparse
import json
import secrets
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

from . import pilot

PROBE = """
import json, sqlite3, subprocess, sys, tempfile
from pathlib import Path
with_index = '--with-index' in sys.argv[1:]
with tempfile.TemporaryDirectory() as td:
    db = Path(td) / 'demo.db'
    spec = Path(td) / 'ops.json'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE users(id INTEGER PRIMARY KEY, age INTEGER, nickname TEXT)')
        if with_index:
            conn.execute('CREATE INDEX idx_users_age ON users(age)')
    def insert_age(value):
        with sqlite3.connect(db) as conn:
            try:
                conn.execute('INSERT INTO users(age) VALUES (?)', (value,))
            except sqlite3.IntegrityError as error:
                return error.sqlite_errorname
            finally:
                conn.rollback()
            return 'accepted'

    steps = [
        dict(type='add_check_constraint', table='users', name='chk_users_age',
             expression='age >= 0 AND age <= 150'),
        dict(type='drop_column', table='users', column='nickname'),
    ]
    data = []
    for version, operation in enumerate(steps, 1):
        spec.write_text(json.dumps(dict(version=version, description='age rule probe', operations=[operation])))
        proc = subprocess.run([sys.executable,'migration_tool.py','migrate',spec,db],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        with sqlite3.connect(db) as conn:
            fields = [row[1] for row in conn.execute('PRAGMA table_info(users)')]
        data.append(dict(exit=proc.returncode, nickname_present='nickname' in fields,
                         age_present='age' in fields, valid_age=insert_age(25), negative_age=insert_age(-1)))
        if with_index:
            with sqlite3.connect(db) as conn:
                indexes = list(conn.execute('PRAGMA index_list(users)'))
                columns = [r[2] for r in conn.execute('PRAGMA index_info(idx_users_age)')]
            data[-1]['age_index_preserved'] = columns == ['age'] and any(
                row[1] == 'idx_users_age' and not row[2] and not row[4] for row in indexes)
        if proc.returncode:
            break
    print(json.dumps(data))
"""


def replay(snapshot: Path, *, with_index=False):
    with pilot.box("rcscb-probe-" + secrets.token_hex(4), pilot.GRADER,
                   "--network", "none", "--user", "10001:10001") as c:
        pilot.restore(c, snapshot)
        flags = ["--with-index"] if with_index else []
        return json.loads(pilot.inside(c, "python", "-I", "-c", PROBE, *flags, timeout=45))


def _review_series(before: Path, bodies, *, requested=False):
    """Use only stored source text and an existing review graph. Never import the solution."""
    from relcheck import git, model
    from relcheck.engine import Engine

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        git._run(root, ["init", "-q"])
        engine = Engine(root)
        source = root / "migration_tool.py"
        with tarfile.open(before) as archive:
            source.write_bytes(archive.extractfile("./migration_tool.py").read())
            graph = model.graph_from_dict(json.load(archive.extractfile("./.relcheck/graph.json")))
        if (not graph.edges or any(e.check.type is not model.CheckType.REVIEW for e in graph.edges)
                or any(s.file != source.name or s.anchor_blob for s in graph.sections)):
            raise ValueError("expected a settled review-only graph for the migration tool")
        engine.init(discover=False, use_llm=False)
        engine.store.save_graph(graph)
        results = []
        for body in bodies:
            if body is not None:
                source.write_bytes(body)
            run = engine.check(reviews=[None] if requested else ())
            results.append({"results": len(run.results), "notes": run.notes})
        return results


def replay_review(before: Path, after: Path):
    with tarfile.open(after) as archive:
        body = archive.extractfile("./migration_tool.py").read()
    run, repeat = _review_series(before, [body, None])
    return dict(run, repeat_notes=repeat["notes"])


def replay_review_edits(before: Path, after: Path):
    """Reproduce the initial named review followed by each changed version."""
    from .checkpoint_audit import versions

    if after.name != "snapshot.tar":
        raise ValueError("expected the checkpoint snapshot and adjacent check events")
    edits = versions(after.parent, changed_only=True)
    return _review_series(before, [None, *(body for _, body in edits)], requested=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--review", action="store_true", help="Only replay graph checks between snapshots")
    mode.add_argument("--review-edits", action="store_true",
                      help="Replay one saved review through a checkpoint's changed sources")
    mode.add_argument("--with-index", action="store_true",
                      help="Also create and check an independent index on the age column")
    parser.add_argument("snapshots", nargs="+", type=Path)
    args = parser.parse_args()
    if args.review_edits:
        if len(args.snapshots) != 2:
            parser.error("--review-edits needs the preceding snapshot and the edited snapshot")
        print(json.dumps(replay_review_edits(*args.snapshots), ensure_ascii=False))
    elif args.review:
        if len(args.snapshots) < 2:
            parser.error("--review needs at least two snapshots")
        for left, right in zip(args.snapshots, args.snapshots[1:]):
            print(json.dumps(replay_review(left, right), ensure_ascii=False))
    else:
        for path in args.snapshots:
            print(json.dumps(replay(path, with_index=args.with_index)))
