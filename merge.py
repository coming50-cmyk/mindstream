"""Read three snapshots and print a result without overwriting any input."""
import argparse
import json
from pathlib import Path
import sys

from mapmerge import merge3


def load(path):
    document = json.loads(path.read_text(encoding="utf-8"))
    ids = set()

    def visit(node, nested=False):
        if not isinstance(node.get("title"), str) or not isinstance(node.get("children", []), list):
            raise ValueError("Each node needs a title and an optional child list.")
        if node.get("kind") == "topic":
            tid = node.get("tid")
            if nested or not isinstance(tid, str) or not tid or tid in ids:
                raise ValueError("Expected a unique topic ID outside any other topic.")
            ids.add(tid)
            nested = True
        elif not nested and node.get("kind") != "group" and node is not document["root"]:
            raise ValueError("Place items inside a topic.")
        for child in node.get("children", []):
            visit(child, nested)

    if document["root"].get("kind") == "topic":
        raise ValueError("The root must be a container.")
    visit(document["root"])
    return document


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("base", "edited", "remote"):
        parser.add_argument(field, type=Path)
    args = parser.parse_args()
    result, report = merge3(load(args.base), load(args.edited), load(args.remote))
    print(json.dumps(result, indent=2))
    print(json.dumps(report), file=sys.stderr)
    sys.exit(2 if report["conflict_fallback"] else 0)
