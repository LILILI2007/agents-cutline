"""Check named instruction endpoints against a Codex project byte budget."""
import argparse
import json
from pathlib import Path
import re
import stat
import sys

NAMES = ("AGENTS.override.md", "AGENTS.md")
KEY = r"[A-Za-z0-9_-]+"
MARK = re.compile(r"<!-- cutline:(" + KEY + r") -->")
LIMIT = 8 * 1024 * 1024


def inspect_path(path, directory=False):
    info = path.lstat()
    valid = stat.S_ISDIR if directory else stat.S_ISREG
    if (not valid(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("expected ordinary file or directory")


def read_doc(path):
    try:
        inspect_path(path)
    except FileNotFoundError:
        return None
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("document too large")
    return raw.decode("utf-8")


def chain(root, target):
    target = Path(target)
    if target.anchor or ".." in target.parts or ":" in str(target):
        raise ValueError("target must be relative to root")
    here = root
    for part in ("", *target.parts):
        here = here / part
        inspect_path(here, directory=True)
        for name in NAMES:
            path = here / name
            text = read_doc(path)
            if text is not None:
                yield path.relative_to(root).as_posix(), text
                break


def audit(root, target, budget, required):
    if budget < 0 or not all(re.fullmatch(KEY, name) for name in required):
        raise ValueError("invalid budget or marker")
    docs = []
    hits = {key: [] for key in required}
    remaining = budget
    full = 0
    for path, text in chain(Path(root), target):
        raw = text.encode()
        prefix = raw[:remaining]
        shown = prefix.decode(errors="replace")
        used = len(prefix) if shown.strip() else 0
        remaining -= used
        cut = len(prefix) < len(raw) and bool(text.strip())
        doc = dict(path=path, size=len(raw), charged=used, truncated=cut)
        if cut:
            doc["first_omitted_line"] = prefix.count(b"\n") + 1
            doc["split_utf8"] = bool(raw[len(prefix)] & 0xc0 == 0x80)
        docs.append(doc)
        offset = 0
        for number, line in enumerate(text.split("\n"), 1):
            match = MARK.fullmatch(line.strip())
            if match and match[1] in hits:
                end = offset + len(line.rstrip().encode())
                hits[match[1]].append(dict(path=path, line=number, needed=full + end,
                                           visible=end <= used))
            offset += len(line.encode()) + 1
        if text.strip():
            full += len(raw)
    checks = {}
    for name, matches in hits.items():
        if not matches:
            checks[name] = dict(state="absent")
        elif len(matches) > 1:
            checks[name] = dict(state="ambiguous", count=len(matches))
        else:
            hit = matches[0]
            checks[name] = dict(state="visible" if hit.pop("visible") else "cut", **hit)
    return dict(target=Path(target).as_posix(), budget=budget, full_bytes=full,
                documents=docs, checks=checks)


def failed(row, only_required):
    if any(item["state"] != "visible" for item in row["checks"].values()):
        return True
    return not only_required and any(doc["truncated"] for doc in row["documents"])


def report(row):
    print(ascii(row["target"]), "full bytes", row["full_bytes"], "budget", row["budget"])
    for doc in row["documents"]:
        print(" ", ascii(doc["path"]), "charged", doc["charged"], "size", doc["size"])
        if doc["truncated"]:
            print("   cut at line", doc["first_omitted_line"],
                  "(split UTF-8)" if doc["split_utf8"] else "")
    for name, item in row["checks"].items():
        print(" ", name, item["state"], end="")
        if "needed" in item:
            print(" ", ascii(item["path"]), "line", item["line"], "needs", item["needed"])
        else:
            print()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("targets", nargs="*", help="directories relative to root (default .)")
    parser.add_argument("--root", default=".", help="explicit project root (default current directory)")
    parser.add_argument("--budget", type=int, default=32768, help="project_doc_max_bytes")
    parser.add_argument("--require", action="append", default=[], metavar="NAME")
    parser.add_argument("--only-required", action="store_true", help="allow unrelated truncation")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.only_required and not args.require:
        parser.error("--only-required needs --require")
    try:
        rows = [audit(args.root, target, args.budget, args.require)
                for target in args.targets or ["."]]
    except (OSError, ValueError, OverflowError):
        print("Cannot audit. Check targets, marker names, budget, file types, UTF-8 and size.",
              file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for row in rows:
            report(row)
    return int(any(failed(row, args.only_required) for row in rows))


if __name__ == "__main__":
    sys.exit(main())
