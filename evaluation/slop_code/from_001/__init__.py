"""Load the pinned first distribution as data. Never extract the historical driver."""
import ast
import hashlib
import io
import json
from pathlib import Path
import tarfile


FROZEN_SHA256 = "7f3d4325e304bff3ddd220d4bfed0e3c48146fbf0c0b60a9cd75decb18d12b08"
SKILL = ".agents/skills/relcheck/SKILL.md"
METADATA = ".agents/skills/relcheck/agents/openai.yaml"

HINT = (
    "\n\nUse $relcheck (`.agents/skills/relcheck/SKILL.md`, CLI `$HOME/.relcheck-tool/bin/relcheck`) "
    "for design assumptions ordinary tests cannot decide. Record why one location depends "
    "on another and what would invalidate that choice. Choose the locations yourself. "
    "Use the entry point that sets the scope, or add it with --watch when relevant. "
    "Keep tool files out of submissions."
)

REQUIRED = (
    "\nEach checkpoint requires a real REVIEW. Keep .relcheck. Read existing questions "
    "with `relcheck list` before editing. Reuse a relevant premise. For the first graph "
    "run `relcheck init --no-hook --no-discover --no-llm`. To register a decision between "
    "existing locations use `relcheck create SOURCE TARGET 'premise and question' --type review`. "
    "After edits run `relcheck check` before revising relations. Only if the relevant "
    "question was absent, open it with `relcheck verify --edge graph:ID --brief`. "
    "Compare it with the requirements and both locations. Recheck affected prior behavior. "
    "Fix conflicts, retain sound decisions. No process report."
)


def distribution(path):
    """Authenticate the exact bytes before parsing any archive member."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != FROZEN_SHA256:
        raise ValueError("unexpected frozen tool archive")
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        def literal(name, key):
            tree = ast.parse(archive.extractfile(name).read())
            return next(ast.literal_eval(node.value) for node in tree.body
                        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                        and node.targets[0].id == key)

        files = {}
        for member in archive:
            name = member.name
            source = name.startswith("relcheck/") and name.endswith(".py") and ".." not in Path(name).parts
            if member.isfile() and (source or name in (SKILL, METADATA)):
                files[name] = archive.extractfile(member).read().decode("utf-8")
        hint = literal("evaluation/swe_milestone/adapter.py", "HINT")
        required = literal("evaluation/slop_code/pilot.py", "REQUIRED")
    return files, hint, required


def payload(base):
    path = base / "runs/database_migration_required_001/initial-treatment.tar"
    files, _, _ = distribution(path)
    files[SKILL] = Path(__file__).with_name("SKILL.md").read_text(encoding="utf-8")
    return json.dumps(files, sort_keys=True).encode()
