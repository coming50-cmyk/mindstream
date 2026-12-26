from copy import deepcopy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mapmerge import content_hash, identify_tree, merge3, topics
from merge import load


def tree(*items, title="Release"):
    topic = {"kind": "topic", "tid": "t0001", "title": title,
             "children": [{"kind": "item", "title": item, "children": []} for item in items]}
    return {"root": {"title": "Plan", "children": [topic]}}


class MergeTests(unittest.TestCase):
    def test_parallel_additions(self):
        original = tree("Build")
        before = deepcopy(original)
        merged, report = merge3(original, tree("Build", "Review"), tree("Build", "Ship"))
        self.assertEqual(original, before)
        self.assertEqual(merged["root"], tree("Build", "Review", "Ship")["root"])
        self.assertEqual(report["conflicts"], 0)

    def test_rename_keeps_remote_work(self):
        merged, _ = merge3(tree(), tree(title="Launch"), tree("Publish"))
        self.assertEqual(merged["root"], tree("Publish", title="Launch")["root"])

    def test_same_item_edited_twice(self):
        _, report = merge3(tree("Draft"), tree("Review"), tree("Discard"))
        self.assertEqual(report["conflict_fallback"], ["t0001"])

    def test_remote_edit_and_local_addition(self):
        merged, _ = merge3(tree("Draft"), tree("Draft", "Run"), tree("Edit"))
        self.assertEqual(merged["root"], tree("Edit", "Run")["root"])

    def test_import_identity_and_normalization(self):
        incoming = {"title": "Index", "children": [{"title": " RELEASE "}, {"title": "Later"}]}
        doc = identify_tree(incoming, tree(), tree())
        self.assertEqual(set(topics(doc)), {"t0001", "t0002"})
        self.assertEqual(content_hash(topics(doc)["t0001"]), content_hash(topics(tree())["t0001"]))

    def test_reject_duplicate_topics(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "map.json"
            doc = tree()
            doc["root"]["children"] *= 2
            path.write_text(json.dumps(doc))
            with self.assertRaises(ValueError):
                load(path)
