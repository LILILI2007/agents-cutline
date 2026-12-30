"""Check named instruction endpoints against a Codex project byte budget."""
import argparse
from io import StringIO
import json
from pathlib import Path
import re
import stat
import sys

NAMES = ("AGENTS.override.md", "AGENTS.md")
KEY = r"[A-Za-z0-9_-]+"
MARK = re.compile(r"<!-- cutline:(" + KEY + r") -->")
LIMIT = 8 * 1024 * 1024
PROJECT_SEPARATOR = "\n\n--- project-doc ---\n\n"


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


def candidates(fallbacks, defaults=NAMES):
    names = list(defaults)
    for name in fallbacks:
        if (not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name.endswith(".") or
                re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", name.split(".")[0].upper())):
            raise ValueError("expected a portable filename")
        if Path(name) not in {Path(n) for n in names}:
            names.append(name)
    return names


def ancestors(root, target):
    target = Path(target)
    if target.anchor or ".." in target.parts or ":" in str(target):
        raise ValueError("target must be relative to root")
    here = root
    for part in ("", *target.parts):
        here = here / part
        inspect_path(here, directory=True)
        yield here


def discovery(directories, markers):
    if not markers:
        return 0, None
    names = candidates(markers, ())
    for index in reversed(range(len(directories))):
        for name in names:
            try:
                info = (directories[index] / name).lstat()
            except FileNotFoundError:
                continue
            if (not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)) or
                    getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError("expected ordinary marker file or directory")
            return index, name
    return len(directories) - 1, None


def chain(root, directories, fallbacks):
    names = candidates(fallbacks)
    for here in directories:
        selected = None
        shadowed = []
        for name in names:
            path = here / name
            if selected is not None:
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(info.st_mode):
                    shadowed.append(name)
                continue
            text = read_doc(path)
            if text is not None:
                selected = path.relative_to(root).as_posix(), text
        if selected is not None:
            yield selected[0], selected[1], shadowed


def unique_fields(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("duplicate key")
    return obj


def prompt_project(source, directory):
    limit = 32 * 1024 * 1024
    if source == "-":
        data = sys.stdin.buffer.read(limit + 1)
    else:
        inspect_path(Path(source))
        with open(source, "rb") as stream:
            data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("prompt too large")
    messages = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_fields)
    if not isinstance(messages, list) or not messages:
        raise ValueError("expected prompt messages")
    header = "# AGENTS.md instructions for "
    bodies = []
    for msg in messages:
        if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
            raise ValueError("invalid item")
        if msg["type"] != "message" or msg.get("role") != "user":
            continue
        if not isinstance(msg.get("content"), list):
            raise ValueError("invalid content")
        for block in msg["content"]:
            if not isinstance(block, dict):
                raise ValueError("invalid block")
            if block.get("type") != "input_text":
                continue
            text = block.get("text")
            if not isinstance(text, str):
                raise ValueError("invalid text")
            if not text.startswith(header):
                continue
            path, opening, body = text[len(header):].partition("\n\n<INSTRUCTIONS>\n")
            end = "\n</INSTRUCTIONS>"
            if not opening or not body.endswith(end) or Path(path) != directory:
                raise ValueError("wrong directory or format")
            body = body[:-len(end)]
            if body.count(PROJECT_SEPARATOR) > 1:
                raise ValueError("ambiguous separator")
            shared, _, project = body.rpartition(PROJECT_SEPARATOR)
            bodies.append((shared, project))
    if len(bodies) > 1:
        raise ValueError("ambiguous instructions")
    return bodies[0] if bodies else ("", None)


def compare_prompt(expected, actual):
    if not expected or PROJECT_SEPARATOR in expected:
        raise ValueError("empty or ambiguous project text")
    if actual is None:
        return dict(state="absent")
    if expected == actual:
        return dict(state="match")
    offset = next((i for i, pair in enumerate(zip(expected, actual)) if pair[0] != pair[1]),
                  min(len(expected), len(actual)))
    return dict(state="different", first_line=expected.count("\n", 0, offset) + 1)


def summarize(matches):
    if not matches:
        return dict(state="absent")
    elif len(matches) > 1:
        return dict(state="ambiguous", count=len(matches))
    else:
        hit = matches[0].copy()
        return dict(state="visible" if hit.pop("visible") else "cut", **hit)


def audit(root, target, budget, required, fallbacks=(), markers=(), prompt=None, local=(),
          reject_global_copy=False):
    required, local = tuple(required), tuple(local)
    hits = {key: [] for key in (*required, *local)}
    if budget < 0 or not all(re.fullmatch(KEY, name) for name in hits):
        raise ValueError("invalid budget or marker")
    docs = []
    remaining = budget
    projected = []
    full = 0
    root = Path(root)
    directories = list(ancestors(root, target))
    start, marker = discovery(directories, markers)
    for path, text, shadowed in chain(root, directories[start:], fallbacks):
        raw = text.encode()
        prefix = raw[:remaining]
        shown = prefix.decode(errors="replace")
        used = len(prefix) if shown.strip() else 0
        remaining -= used
        if used and prompt is not None:
            projected.append(shown)
        cut = len(prefix) < len(raw) and bool(text.strip())
        doc = dict(path=path, size=len(raw), charged=used, truncated=cut)
        if shadowed:
            doc["shadowed"] = shadowed
        if cut:
            doc["first_omitted_line"] = prefix.count(b"\n") + 1
            doc["split_utf8"] = bool(raw[len(prefix)] & 0xc0 == 0x80)
        docs.append(doc)
        offset = 0
        for number, line in enumerate(StringIO(text), 1):
            match = MARK.fullmatch(line.strip())
            if match and match[1] in hits:
                end = offset + len(line.rstrip().encode())
                hits[match[1]].append(dict(path=path, line=number, needed=full + end,
                                           visible=end <= used))
            offset += len(line.encode())
        if text.strip():
            full += len(raw)
    checks = {key: summarize(hits[key]) for key in required}
    row = dict(target=Path(target).as_posix(), budget=budget, full_bytes=full,
               documents=docs, checks=checks)
    if local:
        row["local_checks"] = {
            key: summarize([hit for hit in hits[key] if Path(hit["path"]).parent == Path(target)])
            for key in local
        }
    if prompt is not None:
        shared, actual = prompt_project(prompt, directories[-1].resolve())
        row["prompt"] = compare_prompt("\n\n".join(projected), actual)
        if reject_global_copy and row["prompt"]["state"] == "match":
            visible = (doc for doc in docs if doc["charged"])
            shared = shared.strip()
            row["prompt"]["global_copies"] = [
                doc["path"] for doc, part in zip(visible, projected)
                if shared and not doc["truncated"] and part.strip() == shared]
    if markers:
        row.update(effective_root=directories[start].relative_to(root).as_posix(),
                   root_marker=marker)
    return row


def failed(row, only_required):
    if row.get("prompt", {}).get("global_copies"):
        return True
    if "prompt" in row and row["prompt"]["state"] != "match":
        return True
    for group in ("checks", "local_checks"):
        if any(item["state"] != "visible" for item in row.get(group, {}).values()):
            return True
    return not only_required and any(doc["truncated"] for doc in row["documents"])


def report(row):
    print(ascii(row["target"]), "full bytes", row["full_bytes"], "budget", row["budget"])
    if "prompt" in row:
        result = row["prompt"]
        print("  prompt", result["state"])
        for path in result.get("global_copies", []):
            print("  global text repeated in", ascii(path))
        if "first_line" in result:
            print("  first differing project line", result["first_line"])
    if "effective_root" in row:
        print("  effective root", ascii(row["effective_root"]), "marker", ascii(row["root_marker"]))
    for doc in row["documents"]:
        print(" ", ascii(doc["path"]), "charged", doc["charged"], "size", doc["size"])
        for name in doc.get("shadowed", []):
            print("   shadows", ascii(name))
        if doc["truncated"]:
            print("   cut at line", doc["first_omitted_line"],
                  "(split UTF-8)" if doc["split_utf8"] else "")
    report_checks(row["checks"])
    if "local_checks" in row:
        print("  Local requirements")
        report_checks(row["local_checks"])


def report_checks(checks):
    for name, item in checks.items():
        print(" ", name, item["state"], end="")
        if "needed" in item:
            print(" ", ascii(item["path"]), "line", item["line"], "needs", item["needed"])
        else:
            print()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("targets", nargs="*", help="directories relative to root (default .)")
    parser.add_argument("--root", default=".", help="explicit project root (default current directory)")
    parser.add_argument("--root-marker", action="append", default=[], metavar="NAME",
                        help="use nearest ancestor with any given marker, or target if none (repeatable)")
    parser.add_argument("--fallback", action="append", default=[], metavar="FILE",
                        help="extra project document name in priority order (repeatable)")
    parser.add_argument("--budget", type=int, default=32768, help="project_doc_max_bytes")
    parser.add_argument("--require", action="append", default=[], metavar="NAME")
    parser.add_argument("--require-local", action="append", default=[], metavar="NAME",
                        help="require a marker in each target directory itself (repeatable)")
    parser.add_argument("--only-required", action="store_true", help="allow unrelated truncation")
    parser.add_argument("--prompt-input", help="compare one target to Codex debug JSON, - for stdin")
    parser.add_argument("--reject-global-copy", action="store_true",
                        help="fail on complete project documents repeating the global block")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.only_required and not (args.require or args.require_local):
        parser.error("--only-required needs --require or --require-local")
    if args.prompt_input is not None and len(args.targets) > 1:
        parser.error("--prompt-input supports one target")
    if args.reject_global_copy and args.prompt_input is None:
        parser.error("--reject-global-copy needs --prompt-input")
    try:
        rows = [audit(args.root, target, args.budget, args.require, args.fallback, args.root_marker,
                      args.prompt_input, args.require_local, args.reject_global_copy)
                for target in args.targets or ["."]]
    except (OSError, ValueError, OverflowError, RecursionError):
        if args.prompt_input is not None:
            print("Check prompt JSON, matching working directory and nonempty project text.", file=sys.stderr)
        print("Cannot audit. Check targets, filenames, marker names, budget, file types, UTF-8 and size.",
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
