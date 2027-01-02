#!/usr/bin/env python3
"""Validate and assemble Roaphy release notes.

Standard: https://github.com/Roaphy/.github/blob/main/RELEASES.md

The optional hand-written file .github/release-notes/<tag>.md may contain only
"## Highlights" (at most 3 single-line bullets) and "## Breaking changes".
The release workflow appends GitHub's generated "What's Changed" list and
"Full Changelog" line.
"""
import os
import re
import sys

EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")
ALLOWED = ("## Highlights", "## Breaking changes")


def validate(path):
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    if EMOJI.search(text):
        sys.exit(f"{path}: release notes must not contain emoji")
    counts = {}
    section = None
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            if stripped not in ALLOWED:
                sys.exit(f"{path}:{lineno}: forbidden heading {stripped!r}; only {', '.join(ALLOWED)} are allowed")
            if stripped in counts:
                sys.exit(f"{path}:{lineno}: duplicate heading {stripped!r}")
            section = stripped
            counts[section] = 0
            continue
        if section is None:
            sys.exit(f"{path}:{lineno}: text before the first heading: {stripped!r}")
        if not stripped.startswith("- "):
            sys.exit(f"{path}:{lineno}: each item must be a single-line bullet: {stripped!r}")
        counts[section] += 1
    if "## Highlights" in counts and not 1 <= counts["## Highlights"] <= 3:
        sys.exit(f"{path}: Highlights must have 1 to 3 bullets")
    if "## Breaking changes" in counts and counts["## Breaking changes"] < 1:
        sys.exit(f"{path}: Breaking changes must have at least one bullet")
    return text.strip()


def generated_block(path):
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    kept = []
    keep = False
    for line in lines:
        if line.startswith("## "):
            keep = line == "## What's Changed"
            if keep:
                kept.append(line)
            continue
        if line.startswith("**Full Changelog**"):
            while kept and not kept[-1].strip():
                kept.pop()
            kept.append("")
            kept.append(line)
            break
        if keep:
            kept.append(line)
    return "\n".join(kept).strip()


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--validate":
        validate(sys.argv[2])
        return
    notes_path, generated_path, out_path = sys.argv[1:4]
    notes = validate(notes_path) if os.path.exists(notes_path) else ""
    generated = generated_block(generated_path)
    parts = [part for part in (notes, generated) if part]
    if not parts:
        sys.exit("release body is empty")
    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write("\n\n".join(parts) + "\n")


if __name__ == "__main__":
    main()
