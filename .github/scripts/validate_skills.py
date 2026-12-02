#!/usr/bin/env python3
"""Validate every skill and plugin manifest in this repo. No dependencies.

The same SKILL.md has to load in Claude Code, claude.ai, Codex and every
GitHub Copilot surface (CLI, VS Code, Visual Studio, JetBrains, cloud agent),
so this checks the strictest of their rules:

- frontmatter is present and has `name`, `description` and `license`
- `name`: 1-64 chars, lowercase letters, digits and single hyphens, equal to
  the skill's directory name (Agent Skills spec; VS Code rejects a mismatch)
- `description`: 1-1024 chars (VS Code's limit)
- no `metadata.github-*` keys: `gh skill install` writes those into an
  installed copy, and a copy committed back here would pin every installer
  to a stale tree
- every `references/<file>.md` that a SKILL.md names exists
- every `*.json` manifest parses

Run: python3 .github/scripts/validate_skills.py  (exit 1 on any error)
"""
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
errors = []


def frontmatter(path):
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return None, text
    fields, current = {}, None
    for line in text[4:end].splitlines():
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if m:
            current = m.group(1)
            fields[current] = m.group(2).strip().strip("'\"")
        elif current and line.startswith((" ", "\t")):
            fields[current] = (fields[current] + "\n" + line).strip()
    return fields, text[end + 5:]


skills = sorted(set(ROOT.glob("*/SKILL.md")) | set(ROOT.glob("plugins/*/skills/*/SKILL.md")))
if not skills:
    errors.append("no SKILL.md found")
for path in skills:
    rel = path.relative_to(ROOT)
    before = len(errors)
    fm, body = frontmatter(path)
    if fm is None:
        errors.append(f"{rel}: missing YAML frontmatter")
        continue
    for key in ("name", "description", "license"):
        if not fm.get(key):
            errors.append(f"{rel}: frontmatter `{key}` missing or empty")
    name = fm.get("name", "")
    if name and (len(name) > 64 or not NAME_RE.match(name)):
        errors.append(f"{rel}: name `{name}` must be 1-64 lowercase letters, digits, single hyphens")
    if name and name != path.parent.name:
        errors.append(f"{rel}: name `{name}` does not match directory `{path.parent.name}`")
    desc = fm.get("description", "")
    if len(desc) > 1024:
        errors.append(f"{rel}: description is {len(desc)} chars (max 1024)")
    if re.search(r"^\s+github-[a-z-]+:", fm.get("metadata", ""), re.M) or "github-tree-sha" in fm.get("metadata", ""):
        errors.append(f"{rel}: `metadata.github-*` install provenance committed; strip it (gh skill publish --fix)")
    for ref in sorted(set(re.findall(r"`(references/[A-Za-z0-9_.-]+\.md)`", body))):
        if not (path.parent / ref).is_file():
            errors.append(f"{rel}: names `{ref}`, which does not exist")
    if len(errors) == before:
        print(f"ok  {rel}  name={name} description={len(desc)} chars")

for path in sorted(ROOT.rglob("*.json")):
    if any(part in {".git", "node_modules"} for part in path.parts):
        continue
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        errors.append(f"{path.relative_to(ROOT)}: invalid JSON ({e})")

for e in errors:
    print(f"ERROR {e}", file=sys.stderr)
sys.exit(1 if errors else 0)
