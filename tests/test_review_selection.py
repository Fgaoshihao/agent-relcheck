"""Use unrelated business logic to check advisory evidence about lost filters."""
import json

import pytest

from relcheck import git
from relcheck.cli import main

BEFORE = """def select_users(users, org):
    eligible = [user for user in users if user.org == org]
    names = ", ".join(user.name for user in eligible)
    return names

def send(users, org):
    return select_users(users, org)
"""

AFTER = """def select_users(users, org):
    return render(users)

def render(users):
    names = [u.name for u in users]
    return ", ".join(names)

def send(users, org):
    return select_users(users, org)
"""


@pytest.fixture
def repo(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RELCHECK_EVENTS", raising=False)
    git._run(tmp_path, ["init", "-q"])
    source = tmp_path / "mail.py"
    source.write_text(BEFORE)

    def cli(*args):
        assert main(list(args)) == 0
        return capsys.readouterr().out

    cli("init", "--no-hook", "--no-discover", "--no-llm")
    cli("create", "mail.py::select_users", "mail.py::send", "Only this organisation?", "--type", "review")
    return source, cli


def test_new_helper_consumes_previously_filtered_data(repo, tmp_path, monkeypatch):
    source, cli = repo
    events = tmp_path / "events.jsonl"
    monkeypatch.setenv("RELCHECK_EVENTS", str(events))
    source.write_text(AFTER)
    text = cli("check", "--review")
    assert text.count("Possible filter loss") == 1
    assert "names" in text and "user.org == org" in text and "render:5" in text
    assert text.count("Only this organisation?") == 1
    assert "PASS" not in text and "FAIL" not in text
    event = json.loads(events.read_bytes())
    assert len(event["results"]) == 1 and event["results"][0]["section_changed"]
    assert "user.org" not in events.read_text()
    assert "Possible filter loss" not in cli("check", "--review")
    assert json.loads(cli("check", "--json")) == []
    assert len(json.loads(cli("list", "--json"))) == 1


@pytest.mark.parametrize("after", [
    AFTER.replace("for u in users]", "for u in users if u.org == org]"),
    AFTER.replace("names = [u.name for u in users]",
                  "active = [u for u in users if u.active]\n    names = [u.name for u in active]"),
    AFTER.replace("return render(users)", "return render([m for m in users if m.org == org])"),
    AFTER.replace("names = [u.name for u in users]", "names = [u.name for u in users if u.active]\n"
                  "    if users is None: names = [u.name for u in users]"),
    AFTER.replace("u.name", "u.email"),
    AFTER.replace("return render(users)", "return ''"),
    AFTER.replace("return render(users)", "return client.render(users)"),
    AFTER.replace("names = [u.name for u in users]", "def nested():\n        names = [u.name for u in users]"),
    AFTER + "def unfinished(:\n",
])
def test_unrelated_or_still_filtered_code_is_quiet(repo, after):
    source, cli = repo
    source.write_text(after)
    assert "Possible filter loss" not in cli("check", "--review")


def test_direct_filter_shows_location_without_echoing_string_literals(repo):
    source, cli = repo
    source.write_text(BEFORE.replace(
        '    eligible = [user for user in users if user.org == org]\n'
        '    names = ", ".join(user.name for user in eligible)',
        '    names = [u.name for u in users if u.org != "private-marker"]'))
    cli("check")
    source.write_text(AFTER)
    report = cli("check")
    assert "Possible filter loss" in report and "old line 2" in report
    assert "private-marker" not in report


def test_extraction_under_a_second_relation_still_displays_one_note(repo):
    source, cli = repo
    cli("create", "mail.py::send", "mail.py::select_users", "What about delivery?",
        "--type", "review")
    source.write_text(AFTER)
    report = cli("check")
    assert report.count("REVIEW graph:") == 2
    assert report.count("Possible filter loss") == 1
