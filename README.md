# MindStream

Merge two offline edits to a mind map using their last shared snapshot. This public edition isolates the merge engine so it runs without a model, account, or server.

## Try the three snapshots

    python3 merge.py base.json edited.json remote.json > result.json
    python3 -m unittest -v

The base contains **Build**. One editor added **Review** and another added **Ship**. Open the result to see all three in order. The merge summary goes to standard error.

## How to read a result

- Each topic has a stable string ID. Nested items can use IDs or unique sibling titles. An optional priority marker like [p2] and progress marker like [60%] participate in comparisons.
- The edited map controls layout and topic renames. Remote additions survive. A topic deleted remotely can return if it remains in the edited map.
- An ambiguous item edit keeps the local version with a warning. Exit code 2 means a human should compare the flagged topic with the remote snapshot. Keep all three input files until review is complete.
- The Python API also accepts a conflict resolver. See the tests for a minimal document and the identity mapping helper.

Use Python 3.11 or later. The sample files contain fictional tasks.
