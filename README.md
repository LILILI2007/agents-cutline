# Agents Cutline

Check whether a critical section of project instructions survives Codex's
byte limit in each directory where your team starts work. A root document
can fit on its own and still leave too little room for a child document.
See [Codex #13386](https://github.com/openai/codex/issues/13386)
and [#43075](https://github.com/openai/codex/issues/43075).

## Run locally

Download and extract the release source ZIP. Copy `cutline.py` anywhere.
Use Python 3.9+ with the standard library. No Codex installation, network,
credentials or model call is needed. From a project root run

```sh
python /tools/cutline.py . src tests
```

Supply existing directories relative to the root. With no targets the
tool checks only the root. Use `--root /path/to/repo` from elsewhere.
Each target starts with an independent budget of 32768 bytes. Pass
`--budget N` to match your `project_doc_max_bytes`.

## Protect a rule in CI

Put a unique marker on its own line **after** the section you need.
For example, save the following as AGENTS.md in a scratch directory.

```md
Run tests before publishing.
<!-- cutline:release -->
Optional background goes here.
```

From that directory try

```sh
python /tools/cutline.py --budget 40 --require release
python /tools/cutline.py --budget 60 --require release --only-required --json
```

The first run exits 1 because the marker is cut. The second exits 0
because the marker fits even though some background text is lost.
The marker itself consumes bytes. Use ASCII letters, digits, underscores
or hyphens for names. Spaces inside the comment must match the example.
Surrounding whitespace is ignored. Examples in fenced code also count.

For a repository with two packages try

```sh
python /tools/cutline.py packages/api packages/web --require release --require tests --json
```

Each required marker must occur exactly once in each selected chain.
JSON returns one object per directory. Look under `checks` for
`visible`, `cut`, `absent` or `ambiguous`. A unique match includes its
file, line and `needed` byte budget to retain the complete preceding
nonblank documents through the end of the marker. Move essential rules
earlier or shorten preceding files. Review `documents` for file sizes,
charged bytes, the first omitted line and any split UTF-8 character.
Reports contain paths and requested names. They omit instruction text.

* Exit 0 means all requested checks passed. Without requirements an
  empty chain passes.
* Exit 1 means a requirement failed or nonblank text files were truncated.
  Use `--only-required` with at least one requirement to allow other cuts.
* Exit 2 means invalid arguments, unsupported input or an incomplete scan.

## Scope and validation

This simulates one local project using the
[Codex project loader](https://github.com/openai/codex/blob/main/codex-rs/core/src/agents_md.rs).
It walks from the specified root to each target. In each directory
AGENTS.override.md wins over AGENTS.md even if empty. Only the selected
file is inspected. Whitespace-only prefixes consume no budget. Byte
counts include line endings. Use LF or CRLF and UTF-8 without BOM.
Selected files must be ordinary files up to 8 MiB. Use trusted stable
directories. Links and Windows reparse points at inspected entries are
rejected. No parent traversal in targets.

Set the actual root and budget yourself. Global instructions, custom
fallback names, nested repository detection, trust settings and
multi-environment sessions are outside this model. A visible endpoint
does not verify the preceding wording or guarantee model compliance.

Run `python -m unittest -v` in the extracted directory. Tested on Windows
with Python 3.9, 3.11, 3.12 and 3.14. Marker predictions were compared
with `codex debug prompt-input` in isolated fixtures on CLI 0.147.0 and
0.180.0-alpha.5.1. MIT license.
