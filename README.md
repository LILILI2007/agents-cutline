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

## Require a rule in each package

When several packages share a marker name, a root marker alone can
pass a chain check even if a package has lost its own instructions.
For [nested instructions](https://github.com/openai/codex/issues/12115),
place `<!-- cutline:package-tests -->` after the test instructions in
each package and `<!-- cutline:release -->` in the repository root.

```sh
python /tools/cutline.py packages/api packages/web --require release --require-local package-tests --json
```

Each target needs exactly one local marker in its selected document.
A parent marker with that name neither counts nor creates ambiguity.
Parent documents still consume the shared budget. If an override hides
the package file, only the override can satisfy the local check.
If the target is the root, its selected document is local.

Repeat `--require-local` for more markers. JSON reports these results
under `local_checks` alongside chain-wide `checks`. Both groups must
pass even with `--only-required`. This checks which text fits when
starting in each directory. It cannot establish whether an agent
loads new instructions when it later changes directories.

## Compare the projected text with CLI input

A marker can survive even if an earlier rule changes. To check the
whole projected text, run this from the target directory in a trusted
repository with a compatible Codex CLI. This example uses a shell
that pipes bytes unchanged.

```sh
codex debug prompt-input | python /tools/cutline.py --root /work/repo src --prompt-input - --json
```

Here the current directory must be `/work/repo/src`. Match your budget,
root and fallback settings. A local JSON file can replace `-`. Treat
the capture as sensitive. Keep it out of public logs and Git. The
checker reads up to 32 MiB of UTF-8 JSON and omits the captured text
from reports. It never invokes Codex itself.

* `prompt.state` is `match` when the projected nonblank prefixes joined
  by two LF characters match the project text exactly, including line
  endings. Normal truncation and marker checks still apply.
* `different` reports `first_line` in the joined text, starting at 1.
  `absent` means no recognized user instruction block. Either causes
  exit 1 even with `--only-required`.
* Use one target with nonempty projected text. Invalid JSON, duplicate
  instruction blocks, a different directory and ambiguous project
  delimiters can cause exit 2.

This supports the user instruction wrapper seen in the CLI versions
below. It treats the text after a blank-line-delimited
`--- project-doc ---` as project text. Without that separator the
entire body is compared, so a global-only block can look like project
text. Avoid that reserved separator in documents. The comparison checks
the supplied CLI capture. It cannot verify a desktop session, establish
which file supplied identical text or predict whether a model follows
or recalls a rule. See [Codex #71285](https://github.com/openai/codex/issues/71285).

### Detect repeated global instructions

When the Codex home directory is also the project root, a single
AGENTS.md can appear on both sides of the project separator. We reproduced
[this report](https://github.com/openai/codex/issues/34193) in isolated
directories with the two CLI versions listed below.

```sh
codex debug prompt-input | python /tools/cutline.py --root . --prompt-input - --reject-global-copy --json
```

Run this example at the project root. After an exact project match,
`prompt.global_copies` lists complete, visible project documents whose
text equals the entire nonblank global block after trimming surrounding
whitespace. A nonempty list causes exit 1 even with `--only-required`.
Review whether both scopes need identical rules before changing files.
This does not identify the global file or modify either scope.

An empty list also occurs when there is no separator. Truncated prefixes,
partial overlap and differences in internal line endings do not count.
If the project comparison fails, the list is omitted.

## Explain missing fallback instructions

If you set `project_doc_fallback_filenames = ["CLAUDE.md", "RULES.md"]`
in Codex, pass the same ordered list explicitly.

```sh
python /tools/cutline.py --fallback CLAUDE.md --fallback RULES.md --require release src
```

Check each directory separately. The first existing file wins in order
AGENTS.override.md, AGENTS.md, CLAUDE.md, RULES.md. An empty AGENTS.md
can suppress CLAUDE.md in the same directory even though it consumes no
bytes. In a child with only RULES.md that file still contributes. See
[Codex #22454](https://github.com/openai/codex/issues/22454).

The selected document lists other regular candidates under `shadowed`
when present. Only metadata is checked for these files. Shadowing alone
does not cause a failure. A marker present only in a shadowed document
counts as absent. Use simple portable filenames with ASCII letters,
digits, dots, underscores or hyphens. Paths, trailing dots and common
Windows device names are rejected. The tool never reads Codex config.


## Check nested projects and submodules

Starting inside a Git submodule can exclude the parent AGENTS.md.
See [Codex #30789](https://github.com/openai/codex/issues/30789).
To model the usual Git boundary from the superproject directory, run

```sh
python cutline.py sub/nested --root-marker .git --require release --json
```

If sub/.git is a file and the release marker exists only in the
outer AGENTS.md, the check reports effective_root as sub and release
as absent. To simulate a different project_root_markers configuration,
supply its full list, one --root-marker per name. For example, compare

```sh
python cutline.py sub/nested --root-marker .gitmodules
python cutline.py sub/nested --root-marker .gitmodules --root-marker .git
```

The closest directory containing any named file or directory wins,
even when its matching name comes last. With no match in the search
range, the target itself becomes the effective root and root_marker
is null. The tool never looks above --root. Supply an outer directory
that includes all relevant boundaries. Use portable filenames as for
--fallback. Markers are checked by existence without reading contents.

Documents above the effective root are excluded before byte counting.
Reported paths stay relative to --root. Omitting all --root-marker
options keeps the original fixed-root behavior. No config is changed.
Review which instructions you trust before widening project discovery.

## Scope and validation

This simulates one local project using the
[Codex project loader](https://github.com/openai/codex/blob/main/codex-rs/core/src/agents_md.rs).
It walks from the effective root to each target. In each directory
AGENTS.override.md wins over AGENTS.md even if empty. Only the selected
file is read. Whitespace-only prefixes consume no budget. Byte
counts include line endings. Use LF or CRLF and UTF-8 without BOM.
Selected files must be ordinary files up to 8 MiB. Use trusted stable
directories. Links and Windows reparse points at inspected entries are
rejected. No parent traversal in targets.

Set the actual root and budget yourself. Global instructions, automatic
configuration loading, automatic repository validation, trust settings and
multi-environment sessions are outside this model. A visible endpoint
does not verify the preceding wording or guarantee model compliance.

Run `python -m unittest -v` in the extracted directory. Tested on Windows
with Python 3.9, 3.11, 3.12 and 3.14. Marker predictions were compared
with `codex debug prompt-input` in isolated fixtures on CLI 0.147.0 and
0.180.0-alpha.5.1. MIT license.
