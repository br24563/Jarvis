from __future__ import annotations

import json
import os
import threading

import pytest

from jarvis import storage
from jarvis.storage import load_json, save_json, take_problems


@pytest.fixture(autouse=True)
def fresh():
    take_problems()


def test_round_trip(tmp_path):
    p = tmp_path / "deep" / "notes.json"
    assert load_json(p, [], "notes") == []
    save_json(p, [{"text": "käse ☃"}])
    assert load_json(p, [], "notes") == [{"text": "käse ☃"}]
    assert take_problems() == []


@pytest.mark.parametrize("damage", ['[{"te', "", "{}", "\x00\x00", "null"])
def test_damaged_file_goes_back_one_version_and_is_kept(tmp_path, damage):
    p = tmp_path / "notes.json"
    save_json(p, ["one"])
    save_json(p, ["one", "two"])
    p.write_text(damage)
    assert load_json(p, [], "notes") == ["one"]
    assert load_json(p, [], "notes") == ["one"], "repaired on disk too"
    kept, = tmp_path.glob("notes.json.damaged-*")
    assert kept.read_text() == damage
    problem, = take_problems()
    assert "notes" in problem and take_problems() == []


def test_damaged_with_no_earlier_version_is_still_kept(tmp_path):
    p = tmp_path / "notes.json"
    p.write_text("[broken")
    assert load_json(p, [], "notes") == []
    assert list(tmp_path.glob("notes.json.damaged-*"))
    assert "couldn't repair" in take_problems()[0]


def test_a_failed_write_leaves_the_old_file(tmp_path, monkeypatch):
    p = tmp_path / "notes.json"
    save_json(p, ["one"])

    def full(fd):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(storage.os, "fsync", full)
    with pytest.raises(OSError):
        save_json(p, ["one", "two"])
    assert json.loads(p.read_text()) == ["one"]


def test_unreadable_is_not_treated_as_damaged(tmp_path, monkeypatch):
    p = tmp_path / "notes.json"
    save_json(p, ["one"])
    monkeypatch.setattr(storage, "_read", lambda *a: (_ for _ in ()).throw(PermissionError("locked")))
    with pytest.raises(OSError):
        load_json(p, [], "notes")
    assert json.loads(p.read_text()) == ["one"]


def test_parallel_saves_never_leave_a_broken_file(tmp_path):
    p = tmp_path / "notes.json"
    ts = [threading.Thread(target=lambda i=i: [save_json(p, [i] * 500) for _ in range(5)])
          for i in range(6)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert len(set(json.loads(p.read_text()))) == 1


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_private_files_are_private(tmp_path):
    p = tmp_path / "secret.json"
    save_json(p, ["a"], private=True)
    save_json(p, ["b"], private=True)
    assert p.stat().st_mode & 0o077 == 0
    assert (tmp_path / "secret.json.bak").stat().st_mode & 0o077 == 0
