"""The archive shown in the full OrcaSlicer, and files saved there taken into the archive
(app/domain/orca_mirror.py).
"""
from __future__ import annotations

import os

import pytest

from app.db import Database
from app.domain.archive import Archive
from app.domain.orca_exchange import Exchange
from app.domain.orca_mirror import ACTOR, STORE, Mirror, link_name, unique
from tests.fakes import files


class Rig:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.audit = []
        self.archive = Archive(Database(str(tmp_path / "db.sqlite3")), tmp_path / "files", max_file_bytes=5_000_000,
                               audit=lambda *a: self.audit.append(a))
        self.root = tmp_path / "exchange"
        self.root.mkdir()
        self.now = 1_000_000.0
        self.mirror = Mirror(Exchange(self.root, 5_000_000), self.archive, settle_s=5, clock=lambda: self.now)
        self.tree = self.root / "archive"
        self.n = 0

    def add(self, name="part.bgcode", folder=None):
        self.n += 1
        src = files.bgcode(self.tmp / f"in{self.n}.bgcode", comment=f"file {self.n}") if "comment" in files.bgcode.__code__.co_varnames \
            else files.bgcode(self.tmp / f"in{self.n}.bgcode")
        if self.n > 1:  # different content each time, so each is a file of its own
            with open(src, "ab") as f:
                f.write(b"\n; %d\n" % self.n)
        return self.archive.add(src, name, "ola", folder)

    def save(self, rel, content=None, age=60):
        """As a person saving a file in OrcaSlicer ``age`` seconds ago."""
        p = self.tree / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        self.n += 1
        src = files.bgcode(self.tmp / f"save{self.n}.bgcode")
        p.write_bytes(content if content is not None else src.read_bytes() + b"\n; saved %d\n" % self.n)
        os.utime(p, (self.now - age, self.now - age))
        return p

    def rounds(self, n=2):
        for _ in range(n):
            out = self.mirror.run_once()
        return out

    def listing(self):
        return sorted(str(p.relative_to(self.tree)) for p in self.tree.rglob("*"))


def test_the_folder_shows_the_archive_as_links_and_follows_changes(tmp_path):
    r = Rig(tmp_path)
    brackets = r.archive.create_folder("Brackets", None, "ola")
    small = r.archive.create_folder("Small ones", brackets, "ola")
    top, deep = r.add("lid.bgcode"), r.add("clip v2.bgcode", small)
    r.rounds(1)
    assert r.listing() == ["Brackets", "Brackets/Small ones", "Brackets/Small ones/clip v2.bgcode", "lid.bgcode"]
    link = r.tree / "lid.bgcode"
    assert link.is_symlink() and os.readlink(link) == f"{STORE}/{os.path.basename(r.archive.get(top)['stored_path'])}"
    # Nothing is copied: the folder holds links only
    assert all(p.is_symlink() or p.is_dir() for p in r.tree.rglob("*"))
    r.archive.rename(top, "lid final.bgcode", "ola")
    r.archive.move(deep, None, "ola")
    r.rounds(1)
    assert r.listing() == ["Brackets", "Brackets/Small ones", "clip v2.bgcode", "lid final.bgcode"]
    r.archive.delete(top, "ola")  # to the trash: gone from OrcaSlicer
    r.archive.delete_folder(small, "ola")
    r.rounds(1)
    assert r.listing() == ["Brackets", "clip v2.bgcode"]


def test_two_files_with_one_name_both_show(tmp_path):
    r = Rig(tmp_path)
    a, b = r.add("lid.bgcode"), r.add("lid.bgcode")
    r.rounds(1)
    assert r.listing() == [f"lid ({b}).bgcode", "lid.bgcode"]
    assert unique([(1, "a.gcode.3mf"), (7, "a.gcode.3mf")]) == {1: "a.gcode.3mf", 7: "a (7).gcode.3mf"}
    assert unique([(1, "a/b.stl"), (2, ".hidden")]) == {1: "a_b.stl", 2: "_.hidden"} and len(link_name("x" * 400 + ".3mf").encode()) <= 200


def test_a_saved_file_goes_into_the_archive_in_its_folder_once_it_rests(tmp_path):
    r = Rig(tmp_path)
    brackets = r.archive.create_folder("Brackets", None, "ola")
    r.rounds(1)
    saved = r.save("Brackets/new clip.bgcode", age=1)
    assert r.rounds(3)["waiting"] == 1 and r.archive.files(brackets) == []  # written a second ago: wait
    r.now += 10
    assert r.rounds(1)["added"] == 1
    [f] = r.archive.files(brackets)
    assert (f["original_name"], f["created_by"]) == ("new clip.bgcode", ACTOR)
    assert not saved.exists()
    r.rounds(1)
    assert saved.is_symlink()  # it stands there as the others do
    assert (ACTOR, "file_added", str(f["id"]), "new clip.bgcode") in [a[:4] for a in r.audit]
    assert r.rounds(2)["added"] == 0 and len(r.archive.files(brackets)) == 1  # and is not taken in twice


def test_a_file_saved_beside_the_archive_folder_goes_to_the_top_of_the_archive(tmp_path):
    r = Rig(tmp_path)
    r.rounds(1)
    p = r.root / "benchy.bgcode"
    p.write_bytes(files.bgcode(tmp_path / "b.bgcode").read_bytes())
    os.utime(p, (r.now - 60, r.now - 60))
    (r.root / "sliced").mkdir()
    assert r.rounds(2)["added"] == 1 and not p.exists() and (r.root / "sliced").is_dir()
    assert [f["original_name"] for f in r.archive.files(None)] == ["benchy.bgcode"]
    r.rounds(1)
    assert (r.tree / "benchy.bgcode").is_symlink()


def test_a_folder_made_in_orcaslicer_becomes_an_archive_folder_when_a_file_is_saved_in_it(tmp_path):
    r = Rig(tmp_path)
    r.rounds(1)
    (r.tree / "Empty for now").mkdir()
    r.save("Jigs/Left side/jig.bgcode")
    r.rounds(2)
    jigs = [f for f in r.archive.folders(None) if f["name"] == "Jigs"]
    assert len(jigs) == 1 and [f["name"] for f in r.archive.folders(None)] == ["Jigs"]  # the empty one is no folder yet
    [left] = r.archive.folders(jigs[0]["id"])
    assert [f["original_name"] for f in r.archive.files(left["id"])] == ["jig.bgcode"]
    assert (r.tree / "Empty for now").is_dir()
    r.now += 3600
    os.utime(r.tree / "Empty for now", (r.now - 3600, r.now - 3600))
    r.rounds(1)
    assert not (r.tree / "Empty for now").exists()  # an old empty folder is cleared away


def test_what_orcaslicer_removes_or_changes_never_changes_the_archive(tmp_path):
    r = Rig(tmp_path)
    keep = r.archive.create_folder("Keep", None, "ola")
    fid = r.add("lid.bgcode", keep)
    r.rounds(1)
    link = r.tree / "Keep" / "lid.bgcode"
    link.unlink()
    (r.tree / "Keep").rmdir()
    r.rounds(1)
    assert link.is_symlink() and r.archive.get(fid)["deleted_at"] is None and r.archive.folder(keep)
    link.unlink()
    link.symlink_to("/etc/passwd")  # a link pointed somewhere else is put back, and never followed
    r.rounds(1)
    assert os.readlink(link).startswith(STORE + "/")


def test_what_is_not_a_print_or_model_file_stays_where_it_is(tmp_path):
    r = Rig(tmp_path)
    r.rounds(1)
    for name, content in (("notes.txt", b"hello"), (".hidden.bgcode", b"x"), ("half.bgcode.part", b"x"),
                          ("empty.bgcode", b""), ("big.bgcode", b"x" * 5_000_001)):
        r.save(name, content)
    r.save("broken.3mf", b"this is not a 3mf")
    out = r.rounds(3)
    assert out["added"] == 0 or [f["original_name"] for f in r.archive.files(None)] == ["broken.3mf"]
    for name in ("notes.txt", ".hidden.bgcode", "half.bgcode.part", "empty.bgcode", "big.bgcode"):
        assert (r.tree / name).is_file() and not (r.tree / name).is_symlink(), name
    assert not list((tmp_path / "files").glob("pf-orca-*"))  # nothing left behind in the archive's own folder


def test_links_and_pipes_put_in_the_folder_are_never_followed(tmp_path):
    r = Rig(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.bgcode"
    secret.write_bytes(files.bgcode(tmp_path / "s.bgcode").read_bytes())
    r.rounds(1)
    (r.tree / "stolen.bgcode").symlink_to(secret)  # would copy a file from outside into the archive
    (r.tree / "Elsewhere").symlink_to(outside, target_is_directory=True)
    os.mkfifo(r.tree / "pipe.bgcode")
    r.now += 60
    assert r.rounds(3)["added"] == 0 and r.archive.files(None) == []
    assert secret.is_file() and sorted(p.name for p in outside.iterdir()) == ["secret.bgcode"]
    assert r.listing() == []  # all three are cleared away
    # The whole mirror folder replaced by a link: nothing is written through it
    r.tree.rmdir()
    r.tree.symlink_to(outside, target_is_directory=True)
    r.add("lid.bgcode")
    r.rounds(2)
    assert sorted(p.name for p in outside.iterdir()) == ["secret.bgcode"]


def test_without_an_exchange_folder_nothing_happens(tmp_path):
    r = Rig(tmp_path)
    assert Mirror(Exchange(None), r.archive).run_once() == {"added": 0, "links": 0, "waiting": 0}
