"""V3 topic identity and pure three-way merge (persistence belongs to caller).

The caller must back up S before writing the result, including conflict fallback.
Metadata (timestamps, counters, IDs) never participates in content comparison.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone


def split_marks(title):
    """Optional trailing [p1] to [p5] and [0%] to [100%] markers."""
    match = re.fullmatch(r"(.*?)(?: +\[p([1-5])\])?(?: +\[(100|[0-9]{1,2})%\])?", title, re.I | re.S)
    return match.groups()



def _title(node):
    return node.get("title", node.get("t", ""))


def _children(node):
    return node.get("children", node.get("c", [])) or []


def normalize_title(title):
    return " ".join(unicodedata.normalize("NFKC", str(title)).split()).casefold()


def topics(document):
    """Return tid -> topic, excluding topics nested inside another topic."""
    result = {}

    def visit(node):
        if node.get("kind") == "topic" and node.get("tid"):
            result[node["tid"]] = node
            return
        for child in _children(node):
            visit(child)

    if document:
        visit(document.get("root", document))
    return result


def _canonical(node, omit_title=False):
    title, priority, progress = split_marks(_title(node))
    return [None if omit_title else normalize_title(title), priority, progress,
            [_canonical(child) for child in _children(node)]]


def content_hash(node):
    """Normalized title, marks and ordered structure, without any metadata."""
    return hashlib.sha256(json.dumps(_canonical(node), ensure_ascii=False,
                                    separators=(",", ":")).encode()).hexdigest()


def _next_tid(documents, reserved):
    return max([1] + [int(d.get("next_tid", 1)) for d in documents if d]
               + [int(t[1:]) + 1 for t in reserved if re.fullmatch(r"t\d+", t)])


def identify_tree(edited_root, base_document, server_document, oid_map=None):
    """Identify imported t/c or title/children tree; return a complete V3 document.

    Stable IDs win over unique normalized titles. Nodes underneath a topic are
    always items, even if they carry the ID of a formerly independent topic.
    New IDs reserve the union of B and S, preventing offline allocation clashes.
    """
    references = topics(base_document if base_document is not None else server_document)
    known = {**topics(server_document), **references}
    oid_map = oid_map or (base_document or {}).get("oid_map", {})
    root_match = re.fullmatch(r"ID_ss_(t\d{4,})", edited_root.get("id", edited_root.get("ID", "")))
    root_tid = root_match.group(1) if root_match else edited_root.get("tid")
    root_tid = oid_map.get(edited_root.get("oid", edited_root.get("OId", "")), root_tid)
    if root_tid in known:
        edited_root = {"title": (server_document or {}).get("root", {}).get("title", "Overview"),
                       "children": [edited_root]}
    names = {}
    for tid, node in references.items():
        name = normalize_title(split_marks(_title(node))[0])
        names.setdefault(name, []).append(tid)
    reserved = set(known)
    candidates = {}

    def scan(node):
        tid = node.get("tid")
        match = re.fullmatch(r"ID_ss_(t\d{4,})", node.get("id", node.get("ID", "")))
        tid = match.group(1) if match else tid
        tid = oid_map.get(node.get("oid", node.get("OId", "")), tid)
        if not tid or not re.fullmatch(r"t\d{4,}", str(tid)):
            matches = names.get(normalize_title(split_marks(_title(node))[0]), [])
            tid = matches[0] if len(matches) == 1 else None
        if tid:
            candidates[id(node)] = tid
            reserved.add(tid)
        for child in _children(node):
            scan(child)

    # Root is always a layout container, never an independently identified topic.
    for child in _children(edited_root):
        scan(child)
    next_tid = _next_tid([base_document, server_document], reserved)
    used = set()

    def contains_topic(node):
        return id(node) in candidates or any(contains_topic(c) for c in _children(node))

    def convert(node, under_topic=False):
        nonlocal next_tid
        title = _title(node)
        if under_topic:
            result = {"kind": "item", "title": title,
                      "children": [convert(c, True) for c in _children(node)]}
            for key, alias in (("id", "ID"), ("oid", "OId")):
                value = node.get(key, node.get(alias))
                if isinstance(value, str) and value:
                    result[key] = value
            return result
        tid = candidates.get(id(node))
        if not tid and (node.get("kind") == "group" or any(contains_topic(c) for c in _children(node))):
            return {"kind": "group", "title": title,
                    "children": [convert(c) for c in _children(node)]}
        if not tid or tid in used:
            tid = f"t{next_tid:04d}"
            next_tid += 1
        used.add(tid)
        # Reuse operational metadata, never foreign attributes or stale children.
        result = {k: copy.deepcopy(v) for k, v in known.get(tid, {}).items()
                  if k not in {"title", "children", "kind", "tid"}}
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        result.setdefault("created", stamp)
        result.setdefault("updated", stamp)
        result.setdefault("count", 0)
        result.update(kind="topic", tid=tid, title=title,
                      children=[convert(c, True) for c in _children(node)])
        return result

    result_root = {"title": _title(edited_root),
                   "children": [convert(c) for c in _children(edited_root)]}
    return {"schema": "mindstream-v3", "rev": (server_document or {}).get("rev", 0),
            "next_tid": next_tid, "root": result_root}


class MergeAmbiguity(ValueError):
    """A node correspondence or concurrent edit needs a three-version resolver."""


def _label(node):
    return normalize_title(split_marks(_title(node))[0])


def _align(base, version):
    """Sibling correspondence: stable ID, unique name, then one replacement.

    Multiple unpaired old/new nodes are ambiguous; do not guess by list index.
    """
    pairs, used = {}, set()
    for key in (lambda n: n.get('id') or n.get('oid'), _label):
        for i, old in enumerate(base):
            if i in pairs or not key(old):
                continue
            peers = [j for j, n in enumerate(version) if j not in used and key(n) == key(old)]
            old_peers = [k for k, n in enumerate(base) if k not in pairs and key(n) == key(old)]
            if len(peers) == len(old_peers) == 1:
                pairs[i] = peers[0]
                used.add(peers[0])
    missing = [i for i in range(len(base)) if i not in pairs]
    extra = [j for j in range(len(version)) if j not in used]
    if len(missing) == len(extra) == 1:
        pairs[missing[0]] = extra[0]
        used.add(extra[0])
    elif missing and extra:
        raise MergeAmbiguity('ambiguous node replacements')
    return pairs, [j for j in range(len(version)) if j not in used]


def _additions(base, remote):
    """Return new remote subtrees; renamed old nodes are not additions."""
    bc, sc = _children(base), _children(remote)
    pairs, extra = _align(bc, sc)
    added = [copy.deepcopy(sc[j]) for j in extra]
    for i, j in pairs.items():
        added.extend(_additions(bc[i], sc[j]))
    return added


def merge_topic(base, user, remote):
    """Apply user edits and remote additions recursively without an LLM."""
    if base is None:
        raise MergeAmbiguity('no common topic')
    bt, et, st = (_canonical(n)[:3] for n in (base, user, remote))
    if et != bt and st != bt and et != st:
        raise MergeAmbiguity('same node edited by both sides')
    out = copy.deepcopy(user)
    if et == bt and st != bt:
        out["title"] = _title(remote)
    bc, ec, sc = map(_children, (base, user, remote))
    ep, en = _align(bc, ec)
    sp, sn = _align(bc, sc)
    reverse = {j: i for i, j in ep.items()}
    children = []
    for j, e in enumerate(ec):
        i = reverse.get(j)
        children.append(merge_topic(bc[i], e, sc[sp[i]]) if i in sp else copy.deepcopy(e))
    # A deleted parent stays deleted, but remote additions beneath it survive.
    additions = [copy.deepcopy(sc[j]) for j in sn]
    for i, j in sp.items():
        if i not in ep:
            additions.extend(_additions(bc[i], sc[j]))
    # Preserve multiplicity within either side, deduplicate only equal additions
    # independently made by both sides, never existing nodes in another branch.
    available = [content_hash(ec[j]) for j in en]
    for node in additions:
        h = content_hash(node)
        if h in available:
            available.remove(h)
        else:
            if any(_label(node) == _label(ec[j]) for j in en):
                raise MergeAmbiguity('different additions at same location')
            children.append(node)
    out['children'] = children
    return out


def guard_conflict(base, user, remote, merged):
    """Delta guards, rather than requiring every old remote node to survive.

    Exact user labels include per-node marks. Counts preserve duplicate labels.
    Ambiguous identities are conservatively checked by label deltas.
    """
    from collections import Counter
    def nodes(n):
        yield n
        for c in _children(n):
            yield from nodes(c)
    def labels(n):
        return Counter(_label(x) for x in nodes(n))
    b, e, s, m = map(labels, (base, user, remote, merged))
    user_labels = Counter(normalize_title(_title(x)) for x in nodes(user))
    merged_labels = Counter(normalize_title(_title(x)) for x in nodes(merged))
    if user_labels - merged_labels:
        raise ValueError('user nodes or marks lost')
    if any(m[label] > e[label] for label in b - e):
        raise ValueError('deleted user node resurrected')
    try:
        added = Counter(_label(n) for tree in _additions(base, remote) for n in nodes(tree))
    except MergeAmbiguity:
        added = s - b
    if added - m:
        raise ValueError('remote additions lost')


def merge3(base_document, edited_document, server_document, conflict_fn=None):
    """Return (V3 document, summary); never mutate any input.

    conflict_fn(base_topic, edited_topic, server_topic) returns a merged topic. Exceptions,
    missing callback or invalid results preserve E plus a visible warning. S is
    retained in the caller's mandatory pre-merge whole-document backup.
    """
    edited = topics(edited_document)
    server = topics(server_document)
    base = topics(base_document)
    summary = {"changed": 0, "deleted": 0, "added": 0, "conflicts": 0,
               "conflict_fallback": [], "preserved_server": []}
    merged = {}
    append = []
    if base_document is None:
        merged = copy.deepcopy(edited)
    else:
        # E order is important for layout; S order governs appended topics.
        for tid in dict.fromkeys([*edited, *server]):
            e, s, b = edited.get(tid), server.get(tid), base.get(tid)
            if e is None:
                if b is not None and content_hash(s) == content_hash(b):
                    continue
                merged[tid] = copy.deepcopy(s)
                append.append(tid)
                if b is not None:
                    summary["preserved_server"].append(tid)
                continue
            if s is None:
                merged[tid] = copy.deepcopy(e)
                continue
            eh, sh = content_hash(e), content_hash(s)
            bh = content_hash(b) if b is not None else None
            # Renaming is orthogonal to body editing. A user-only rename should
            # keep the latest server body without spending a conflict LLM call.
            rename_only = b is not None and _canonical(e, True) == _canonical(b, True)
            if eh == sh or eh == bh or rename_only:
                out = copy.deepcopy(s)
            elif sh == bh:
                out = copy.deepcopy(e)
                # E came from a snapshot; preserve newest operational metadata.
                for key in ("created", "updated", "count"):
                    if key in s:
                        out[key] = copy.deepcopy(s[key])
            else:
                try:
                    out = merge_topic(b, e, s)
                except MergeAmbiguity:
                    summary["conflicts"] += 1
                    try:
                        if conflict_fn is None:
                            raise ValueError("no conflict resolver")
                        out = conflict_fn(copy.deepcopy(b), copy.deepcopy(e), copy.deepcopy(s))
                        if not isinstance(out, dict) or not isinstance(out.get("children"), list) or not isinstance(out.get("title"), str):
                            raise ValueError("invalid conflict resolution")
                        guard_conflict(b, e, s, out)
                        out = copy.deepcopy(out)
                    except Exception:
                        out = copy.deepcopy(e)
                        out.setdefault("children", []).append({"kind": "item",
                            "title": "Conflict: review the remote version", "children": []})
                        summary["conflict_fallback"].append(tid)
                for key in ("created", "updated", "count"):
                    if key in s:
                        out[key] = copy.deepcopy(s[key])
            # The editor controls renames; otherwise use a server-side rename.
            if b is None or normalize_title(_title(e)) != normalize_title(_title(b)):
                out["title"] = _title(e)
            else:
                out["title"] = _title(s)
            out.update(kind="topic", tid=tid)
            merged[tid] = out

    def layout(node):
        if node.get("kind") == "topic":
            return copy.deepcopy(merged.get(node["tid"]))
        result = copy.deepcopy(node)
        result["children"] = []
        for child in node.get("children", []):
            value = layout(child)
            if value is not None:
                result["children"].append(value)
        return result

    root = layout(edited_document["root"])
    root["children"].extend(copy.deepcopy(merged[tid]) for tid in append)
    for tid, node in merged.items():
        if tid not in server:
            summary["added"] += 1
        elif content_hash(node) != content_hash(server[tid]):
            summary["changed"] += 1
    summary["deleted"] = len(set(server) - set(merged))
    return {"schema": "mindstream-v3", "rev": server_document.get("rev", 0) + 1,
            "next_tid": _next_tid([base_document, edited_document, server_document], set(merged)),
            "root": root}, summary
