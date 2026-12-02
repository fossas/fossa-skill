#!/usr/bin/env python3
"""Lint every skill's frontmatter and every JSON manifest in this repo.

The same SKILL.md is read by Claude Code, claude.ai, Codex and the GitHub
Copilot surfaces (CLI, VS Code, Visual Studio, JetBrains, cloud agent). This
checks the strictest of their documented rules. It does not start any agent,
so it cannot prove a skill loads; it catches the mistakes that stop one loading.

- frontmatter is a YAML mapping (parsed with PyYAML) with non-empty string
  `name`, `description` and `license`
- `name`: 1-64 chars, lowercase letters, digits and single hyphens, equal to
  the skill's directory name (Agent Skills spec; VS Code rejects a mismatch)
- `description`: 1-1024 chars (VS Code's limit)
- no install provenance under `metadata`: `gh skill install` writes
  `github-*` keys (and `--from-local` writes `local-path`, an absolute path on
  the installer's machine) into an installed copy; a copy committed back here
  would pin installers to a stale tree or publish a local path
- every `references/<file>.md` a SKILL.md names, in backticks or as a
  Markdown link target, exists
- every `*.json` manifest parses

Run: python3 .github/scripts/validate_skills.py  (needs PyYAML; exit 1 on any error)
"""
import json
import pathlib
import re
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
errors = []


def frontmatter(path):
    """Return (mapping or None, error or None, body)."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return None, "missing YAML frontmatter", text
    end = text.find("\n---\n", 4)
    if end == -1:
        return None, "frontmatter is not closed with ---", text
    try:
        fields = yaml.safe_load(text[4:end])
    except yaml.YAMLError as e:
        return None, f"frontmatter is not valid YAML ({e})", text
    if not isinstance(fields, dict):
        return None, "frontmatter is not a YAML mapping", text
    return fields, None, text[end + 5:]


skills = sorted(set(ROOT.glob("*/SKILL.md")) | set(ROOT.glob("plugins/*/skills/*/SKILL.md")))
if not skills:
    errors.append("no SKILL.md found")
for path in skills:
    rel = path.relative_to(ROOT)
    before = len(errors)
    fm, err, body = frontmatter(path)
    if err:
        errors.append(f"{rel}: {err}")
        continue
    for key in ("name", "description", "license"):
        if not isinstance(fm.get(key), str) or not fm[key].strip():
            errors.append(f"{rel}: frontmatter `{key}` missing, empty, or not a string")
    name = fm.get("name") if isinstance(fm.get("name"), str) else ""
    if name and (len(name) > 64 or not NAME_RE.match(name)):
        errors.append(f"{rel}: name `{name}` must be 1-64 lowercase letters, digits, single hyphens")
    if name and name != path.parent.name:
        errors.append(f"{rel}: name `{name}` does not match directory `{path.parent.name}`")
    desc = fm.get("description") if isinstance(fm.get("description"), str) else ""
    if len(desc) > 1024:
        errors.append(f"{rel}: description is {len(desc)} chars (max 1024)")
    meta = fm.get("metadata") if isinstance(fm.get("metadata"), dict) else {}
    leaked = sorted(k for k in meta if str(k).startswith("github-") or k == "local-path")
    if leaked:
        errors.append(f"{rel}: install provenance committed (metadata: {', '.join(leaked)}); strip it (gh skill publish --fix)")
    refs = re.findall(r"`(references/[A-Za-z0-9_./-]+\.md)`", body) + re.findall(r"\]\((references/[A-Za-z0-9_./-]+\.md)(?:#[^)]*)?\)", body)
    for ref in sorted(set(refs)):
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
