"""Moving files and folders, and Undo: what follows, each refusal, and a move that fails half way. A throwaway library
under a temp folder; no server, no printer."""
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="spooldog-mover-")
os.environ.update(PRINTS_ROOT=os.path.join(_TMP, "root"), PRINTS_DATA=os.path.join(_TMP, "data"),
                  PRINTS_CACHE=os.path.join(_TMP, "cache"), PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent",
                  PRINTS_FILAMENTS="Workshop/Lists/Filaments.md")
os.makedirs(os.environ["PRINTS_ROOT"])
os.makedirs(os.environ["PRINTS_DATA"])

import queue_service as qs  # noqa: E402  (needs the temp folders above)
import catalogs  # noqa: E402
import credits  # noqa: E402
import filer  # noqa: E402
import library  # noqa: E402
import mover  # noqa: E402
import settings  # noqa: E402
import sources  # noqa: E402
import store  # noqa: E402
import tags  # noqa: E402
from config import AppError  # noqa: E402

ROOT, DATA = library.ROOT, mover.DATA
HOOK = "Garden/Hook/source/hook.stl"


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


def put(rel, text="solid a\nendsolid a\n"):
    full = os.path.join(ROOT, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(text)


def tree():
    out = {}
    for d, dirs, names in os.walk(ROOT):
        for n in dirs:
            out[os.path.relpath(os.path.join(d, n), ROOT)] = None
        for n in names:
            with open(os.path.join(d, n), "rb") as f:
                out[os.path.relpath(os.path.join(d, n), ROOT)] = f.read()
    return out


class Mover(unittest.TestCase):
    def setUp(self):
        for d in (ROOT, DATA):
            for n in os.listdir(d):
                p = os.path.join(d, n)
                shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        sources.reload()
        self.filer_log("Garden/Hook/source/hook.stl", "Garden/Hook")
        put(HOOK)
        put("Garden/Hook/source/hook_wide.stl")
        put("Garden/Hook/references/wall.jpg", "wall")
        put("Garden/Pot/pot.stl")
        put("Garden/Pot/references/wall.jpg", "pot")
        put("Workshop/Rack/source/rack.stl")
        put("Workshop/Lists/Filaments.md", "x")
        put("Workshop/Lists/list.txt", "x")

    def filer_log(self, dst, project):
        filer._save(DATA, {"log": [{"id": "1", "t": "2026-01-01 10:00", "src": "hook.stl", "dst": dst, "size": 1,
                                    "project": project, "category": "Garden"}], "ignore": []})

    def lists(self, top="Garden/Hook"):
        """Put the hook, its project folder and its picture in every list the site keeps."""
        with tags.TAG_STORE.lock:
            tags.TAG_STORE.save({"version": 1, "paths": {HOOK: ["wall"], top: ["garden"]}})
            tags.HIDDEN_STORE.save({"version": 1, "paths": [HOOK], "collections": []})
        credits.STORE.save({"version": 1, "paths": {HOOK: {"creator": "Someone"}}, "catalogs": {}, "orphaned": []})
        store.COLL_STORE.save({"version": 1, "collections": [
            {"id": "fav", "name": "Favourites", "items": [HOOK]},
            {"id": "abc1", "name": "All hooks", "items": [], "smart": {"path": top}}]})
        doc = catalogs._doc()
        doc["catalogs"] = [{"id": "c:1", "name": "Hooks", "folder": top, "files": [HOOK],
                            "cover": {"type": "file", "path": HOOK}}]
        catalogs.STORE.save(doc)
        item = qs.q_add({"path": HOOK, "copies": 2})
        again = qs.q_add({"path": "Garden/Hook/source/hook_wide.stl", "source": HOOK})
        self.ids = item["id"], again["id"]

    def kept(self):
        """Everything the data folder says about paths, as text without the moves themselves."""
        out = {}
        for n in ("tags.json", "hidden.json", "credits.json", "collections.json", "catalogs.json", "queue.json", "filer.json"):
            with open(os.path.join(DATA, n), encoding="utf-8") as f:
                out[n] = json.load(f)
        return out

    def item(self, i):
        return next(x for x in store.QUEUE_STORE.load()["items"] if x["id"] == self.ids[i])

    def known(self, folder):
        return sorted(e[1] for e in library.get_index().entries if e[1].startswith(folder + "/") and e[0] == "model")

    def test_counts_are_right_before_the_library_is_read_again(self):
        hooks = ["Garden/Hook/source/hook.stl", "Garden/Hook/source/hook_wide.stl"]
        library.build_index()
        mover.move({"paths": [HOOK], "to": "Workshop/Rack/source"})
        self.assertEqual(self.known("Garden/Hook"), hooks[1:])
        self.assertIn("Workshop/Rack/source/hook.stl", self.known("Workshop/Rack"))
        gone = library.delete_file(hooks[1])
        self.assertEqual(self.known("Garden/Hook"), [])
        self.assertEqual(library.grid("Garden/Hook", flat=True)["total"], 0)
        library.undelete_file(gone["trash"], gone["was"])
        self.assertEqual(self.known("Garden/Hook"), hooks[1:])
        library.delete_folder("Garden/Pot")
        self.assertEqual(self.known("Garden/Pot"), [])

    def test_a_delete_during_a_read_is_not_undone_by_it(self):
        library.build_index()
        put("Garden/Pot/new.stl")
        walk = library._walk

        def read_then_delete(*a):
            part = walk(*a)
            library.delete_file("Garden/Pot/pot.stl")
            return part
        with mock.patch.object(library.library_index, "_walk", read_then_delete):
            library.build_index()
        self.assertEqual(self.known("Garden/Pot"), ["Garden/Pot/new.stl"])

    def refused(self, words, paths, to="Workshop/Rack", **more):
        before, moves = tree(), mover.STORE.load()
        with self.assertRaisesRegex(AppError, words):
            mover.move(dict({"paths": paths, "to": to}, **more))
        self.assertEqual((tree(), mover.STORE.load()), (before, moves))

    # ---------------------------------------------------------------- moved and undone
    def test_a_file_moves_with_everything_and_back(self):
        self.lists()
        files, kept = tree(), self.kept()
        r = mover.move({"paths": [HOOK], "to": "Workshop/Rack"})
        new = "Workshop/Rack/source/hook.stl"
        self.assertEqual((r["ok"], r["moved"]), (True, [{"from": HOOK, "to": new}]))
        self.assertEqual(tags.TAG_STORE.load()["paths"], {new: ["wall"], "Garden/Hook": ["garden"]})
        self.assertEqual(tags.HIDDEN_STORE.load()["paths"], [new])
        self.assertEqual(list(credits.STORE.load()["paths"]), [new])
        fav, smart = store.COLL_STORE.load()["collections"]
        self.assertEqual((fav["items"], smart["smart"]["path"]), ([new], "Garden/Hook"))
        cat = catalogs._doc()["catalogs"][0]
        self.assertEqual((cat["folder"], cat["files"], cat["cover"]["path"]), ("Garden/Hook", [new], new))
        self.assertEqual((self.item(0)["path"], self.item(1)["source"]), (new, new))
        e = filer._load(DATA)["log"][0]
        self.assertEqual((e["dst"], e["project"], e["category"]), (new, "Workshop/Rack", "Workshop"))
        self.assertIn("Garden/Hook/references/wall.jpg", tree())     # the project still has a model: its picture stays
        back = mover.move({"undo": r["undo"]})
        self.assertEqual(back["moved"], [{"from": new, "to": HOOK}])
        self.assertEqual((tree(), self.kept()), (files, kept))
        with self.assertRaisesRegex(AppError, "nothing to undo"):
            mover.move({"undo": r["undo"]})

    def test_a_folder_moves_with_everything_and_back(self):
        self.lists()
        files, kept = tree(), self.kept()
        r = mover.move({"paths": ["Garden/Hook"], "to": "Workshop"})
        self.assertEqual(r["moved"], [{"from": "Garden/Hook", "to": "Workshop/Hook"}])
        new = "Workshop/Hook/source/hook.stl"
        self.assertEqual(tags.TAG_STORE.load()["paths"], {new: ["wall"], "Workshop/Hook": ["garden"]})
        fav, smart = store.COLL_STORE.load()["collections"]
        self.assertEqual((fav["items"], smart["smart"]["path"]), ([new], "Workshop/Hook"))
        self.assertEqual(catalogs._doc()["catalogs"][0]["folder"], "Workshop/Hook")
        self.assertEqual((self.item(0)["path"], self.item(1)["source"]), (new, new))
        self.assertEqual(filer._load(DATA)["log"][0]["project"], "Workshop/Hook")
        self.assertEqual([x["path"] for x in library.refs_list(new)["items"]], ["Workshop/Hook/references/wall.jpg"])
        mover.move({"undo": r["undo"]})
        self.assertEqual((tree(), self.kept()), (files, kept))

    def test_pictures_follow_into_another_project_and_back(self):
        """A project put inside another one, and a project whose last model leaves: both keep their pictures."""
        store.COLL_STORE.save({"version": 1, "collections": [
            {"id": "fav", "name": "Favourites", "items": ["Garden/Hook/references/wall.jpg"]}]})
        files = tree()
        for paths, model in ((["Garden/Hook"], "Garden/Pot/Hook/source/hook.stl"),
                             ([HOOK, "Garden/Hook/source/hook_wide.stl"], "Garden/Pot/hook.stl")):
            r = mover.move({"paths": paths, "to": "Garden/Pot"})
            self.assertEqual([x["name"] for x in library.refs_list(model)["items"]], ["wall (2).jpg", "wall.jpg"])
            self.assertEqual(tree()["Garden/Pot/references/wall (2).jpg"], b"wall")
            self.assertEqual(store.COLL_STORE.load()["collections"][0]["items"], ["Garden/Pot/references/wall (2).jpg"])
            self.assertEqual(len(r["moved"]), len(paths))
            mover.move({"undo": r["undo"]})
            self.assertEqual(tree(), files)
            self.assertEqual(store.COLL_STORE.load()["collections"][0]["items"], ["Garden/Hook/references/wall.jpg"])

    def test_new_folder_is_made_and_goes_with_undo(self):
        files = tree()
        r = mover.move({"paths": [HOOK, "Garden/Pot"], "to": "Workshop", "new": "Cas/tle "})
        self.assertEqual([x["to"] for x in r["moved"]], ["Workshop/Castle/hook.stl", "Workshop/Castle/Pot"])
        self.assertEqual(mover.targets()["targets"][0], {"path": "Workshop/Castle", "label": "Castle", "in": "Workshop"})
        mover.move({"undo": r["undo"]})
        self.assertEqual(tree(), files)
        self.refused("already a folder called Rack", [HOOK], to="Workshop", new="Rack")

    def test_a_taken_name_gets_a_number_and_nothing_is_overwritten(self):
        put("Workshop/Rack/source/hook.stl", "other")
        put("Garden/Pot/hook.stl", "third")
        r = mover.move({"paths": [HOOK, "Garden/Pot/hook.stl"], "to": "Workshop/Rack"})
        self.assertEqual([x["to"] for x in r["moved"]],
                         ["Workshop/Rack/source/hook (2).stl", "Workshop/Rack/source/hook (3).stl"])
        self.assertEqual(tree()["Workshop/Rack/source/hook.stl"], b"other")
        put(HOOK, "newer")                                      # its old name is taken too when it comes back
        mover.move({"undo": r["undo"]})
        self.assertEqual(tree()[HOOK], b"newer")
        self.assertIn("Garden/Hook/source/hook (2).stl", tree())
        self.assertEqual(tree()["Garden/Pot/hook.stl"], b"third")

    # ---------------------------------------------------------------- refused
    def test_refusals(self):
        with zipfile.ZipFile(os.path.join(ROOT, "Garden/Pot/set.zip"), "w") as z:
            z.writestr("a.stl", "x")
        put("loose.stl")
        put("Workshop/Hook/x.stl")
        self.refused("inside a pack", ["Garden/Pot/set.zip/a.stl"])
        self.refused("is a pack", [HOOK], to="Garden/Pot/set.zip")
        self.refused("main folders", ["Garden"])
        self.refused("not filed yet", ["loose.stl"])
        self.refused("into itself", ["Garden/Hook"], to="Garden/Hook/source")
        self.refused("into itself", ["Garden/Hook"], to="Garden/Hook", new="Inner")
        self.refused("already a folder called Hook in Workshop", ["Garden/Hook"], to="Workshop")
        self.refused("Already in Garden / Hook / source", [HOOK], to="Garden/Hook/source")
        self.refused("not there any more", [HOOK, "Garden/Hook/source/gone.stl"])
        self.refused("not there any more", ["../outside.stl"])
        self.refused("folder is not there", [HOOK], to="Garden/Nope")
        self.refused("Pick a folder", [HOOK], to="")
        self.refused("Pick what to move", [])
        self.refused("filament list", ["Workshop/Lists"], to="Garden")

    def test_read_only_places_on_either_side(self):
        put("Archive/Sets/Tower/tower.stl")
        settings.update({"protected": [{"path": "Archive/Sets", "label": "Sets"}]})
        self.refused("Sets library", ["Archive/Sets/Tower/tower.stl"])
        self.refused("Sets library", [HOOK], to="Archive/Sets/Tower")
        put("Archive/x/y.stl")
        extra = os.path.join(_TMP, "second")
        os.makedirs(os.path.join(extra, "Box"), exist_ok=True)
        with open(os.path.join(extra, "Box", "box.stl"), "w", encoding="utf-8") as f:
            f.write("x")
        self.assertEqual(sources.add({"name": "Second", "path": extra})[0], 201)
        self.refused("only reads", ["Second/Box/box.stl"])
        self.refused("only reads", [HOOK], to="Second/Box")
        library.build_index()
        shown = [t["path"] for t in mover.targets()["targets"]]
        self.assertIn("Workshop/Rack", shown)
        self.assertFalse([p for p in shown if p.startswith(("Archive/Sets", "Second"))], shown)

    def test_busy_in_the_queue_is_refused_and_waiting_is_not(self):
        self.lists()
        for state in ({"sending": {"job": "j", "t0": 1}}, {"ask": {"state": "waiting"}}):
            with store.QUEUE_STORE.lock:
                q = store.QUEUE_STORE.load()
                q["items"][0].pop("sending", None)
                q["items"][0].update(state)
                store.QUEUE_STORE.save(q)
            self.refused("prepared for the printer", [HOOK])
            self.refused("prepared for the printer", ["Garden/Hook"], to="Workshop")
        q["items"][0].pop("ask")
        store.QUEUE_STORE.save(q)
        with qs.send_lock:                  # a job is being read for the printer; its item doesn't say so yet
            self.refused("prepared for the printer", [HOOK])
        self.assertTrue(mover.move({"paths": [HOOK], "to": "Workshop/Rack"})["ok"])

    # ---------------------------------------------------------------- failures and restarts
    def test_a_failure_half_way_leaves_nothing_moved(self):
        self.lists()
        files, kept = tree(), self.kept()
        real, calls = os.rename, []

        def second_fails(a, b):
            calls.append(a)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            return real(a, b)

        body = {"paths": [HOOK, "Garden/Pot"], "to": "Workshop", "new": "Castle"}
        with mock.patch.object(mover.os, "rename", second_fails), self.assertRaisesRegex(AppError, "disk is full"):
            mover.move(body)
        self.assertEqual((tree(), self.kept()), (files, kept))
        # the files moved, but a list can't be written: files and lists go back
        for store_ in (catalogs.STORE, store.COLL_STORE, mover.STORE):
            save, n = store_.save, []

            def once(d):
                n.append(1)
                if len(n) == 1:
                    raise OSError(28, "No space left on device")
                return save(d)

            with mock.patch.object(store_, "save", once), self.assertRaisesRegex(AppError, "Nothing was moved"):
                mover.move(body)
            self.assertEqual((tree(), self.kept()), (files, kept))
            self.assertEqual(mover.STORE.load()["moves"], [])

    def test_undo_after_a_restart_and_a_later_rename(self):
        r = mover.move({"paths": [HOOK], "to": "Workshop/Rack"})
        library.rename_project("Workshop/Rack", "Shelf")
        library.rename_project("Garden/Hook", "Hooks")
        mover.STORE = store.JsonStore(mover.STORE.path, mover.STORE._default_factory)      # nothing kept in memory
        self.assertEqual(mover.targets()["targets"][0]["path"], "Workshop/Shelf")
        back = mover.move({"undo": r["undo"]})
        self.assertEqual(back["moved"], [{"from": "Workshop/Shelf/source/hook.stl", "to": "Garden/Hooks/source/hook.stl"}])
        self.assertIn("Garden/Hooks/source/hook.stl", tree())

    def test_undo_refused_when_the_file_is_gone_and_50_are_kept(self):
        r = mover.move({"paths": [HOOK], "to": "Workshop/Rack"})
        os.remove(os.path.join(ROOT, "Workshop/Rack/source/hook.stl"))
        with self.assertRaisesRegex(AppError, "not where it was moved to"):
            mover.move({"undo": r["undo"]})
        for i in range(26):
            mover.move({"paths": ["Garden/Pot"], "to": "Workshop"})
            mover.move({"paths": ["Workshop/Pot"], "to": "Garden"})
        self.assertEqual(len(mover.STORE.load()["moves"]), mover.KEEP)

    def test_targets(self):
        put("Garden/Hook/extra/note.stl")
        library.build_index()
        got = [t["path"] for t in mover.targets("", "Garden/Pot/pot.stl")["targets"]]
        self.assertNotIn("Garden/Pot", got)
        self.assertFalse([p for p in got if p.endswith(("/source", "/references"))], got)
        put("Garden/Pot/hook_small.stl")
        library.build_index()
        got = [t["path"] for t in mover.targets("", "Garden/Pot/hook_small.stl")["targets"]]
        self.assertEqual(got[0], "Garden/Hook")                 # files named like it are there
        self.assertEqual(got[1:], sorted(got[1:], key=lambda p: p.rsplit("/", 1)[-1].lower()))
        mover.move({"paths": [HOOK], "to": "Workshop/Rack"})
        self.assertEqual(mover.targets("", "Garden/Pot/hook_small.stl")["targets"][0]["path"], "Workshop/Rack")
        self.assertEqual([t["path"] for t in mover.targets("garden ext")["targets"]], ["Garden/Hook/extra"])


if __name__ == "__main__":
    unittest.main()
