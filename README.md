# fossa-skill — an agent skill for the FOSSA API

An [Agent Skill](https://agentskills.io) that teaches Claude, GitHub Copilot, and other agents that read `SKILL.md` to drive FOSSA (app.fossa.com) through its REST API: check scans, pull and ignore issues, generate attribution reports and SBOMs, fix misidentified dependencies, correct licenses, and manage policies, teams, users, and release groups — the happy paths, with the real-world gotchas documented.

The skill is plain Markdown + `curl`/`jq` recipes. No runtime, no dependencies, nothing to host — your security team can read every line of what it does.

## Install

The `fossa/` directory is the whole skill. Every agent below loads the same files; only where they live differs.

**Any agent, with the GitHub CLI** (2.90 or later; `gh skill` is in public preview):

```bash
gh skill install fossas/fossa-skill fossa --agent github-copilot --scope user   # or --agent claude-code, --scope project
gh skill update fossa                                                           # later, to pull changes
```

At project scope GitHub Copilot (and Codex, Cursor and others) share `.agents/skills/`; add `--pin <tag-or-sha>` to hold a version. Install `fossa` only: `fossa-triage` (under `plugins/`) needs the fossa-pr plugin's MCP server and does nothing on its own.

**Claude Code (CLI/IDE):** copy the `fossa/` directory into `~/.claude/skills/` (personal) or `<repo>/.claude/skills/` (per-project). The copy commands in this README run from inside a clone of this repo (`git clone https://github.com/fossas/fossa-skill && cd fossa-skill`):

```bash
mkdir -p ~/.claude/skills && cp -r fossa ~/.claude/skills/
```

Then just ask Claude to do FOSSA things ("check if my scan finished", "generate a CycloneDX SBOM for project X") — or invoke it explicitly with `/fossa`.

**claude.ai (web/desktop):** zip the `fossa/` directory and upload it under Settings → Capabilities → Skills.

### GitHub Copilot

Copilot reads skills in Copilot CLI, agent mode in VS Code (1.108+), Visual Studio (18.6+) and JetBrains IDEs (preview), and Copilot cloud agent on github.com ([About agent skills](https://docs.github.com/en/copilot/concepts/agents/about-agent-skills); IDE versions per GitHub's Copilot feature matrix).

- **Personal** (Copilot CLI and the IDEs, every repo): `~/.copilot/skills/fossa/`.
- **Per repository** (everyone working in the repo, and what cloud agent reads): commit it as `.github/skills/fossa/` (`.agents/skills/` and `.claude/skills/` also work).

```bash
# run from inside your clone of this repo, like the Claude Code command above
mkdir -p ~/.copilot/skills && cp -r fossa ~/.copilot/skills/                                    # personal
mkdir -p /path/to/your-repo/.github/skills && cp -r fossa /path/to/your-repo/.github/skills/    # per repository; then commit it in your-repo
```

Copilot picks the skill from its description when you mention FOSSA; to call it explicitly, type `/fossa` in VS Code chat, or say "use the /fossa skill to …" in Copilot CLI (run `/skills reload` after copying it in a running session).

**Copilot cloud agent** runs each session in a **Cloud** sandbox (the default) or on **GitHub Actions**; you pick when you start the session and can't change it afterwards ([About cloud sandboxes](https://docs.github.com/en/copilot/concepts/security-governance-and-network-settings/about-cloud-sandboxes)). A registered custom environment is a third option this guide doesn't cover. Cloud and Actions both read the same two repository settings, and need them before they can reach FOSSA:

1. **Token:** Settings → Secrets and variables → **Agents** → New repository secret, named `FOSSA_API_KEY` ([docs](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/configure-secrets-and-variables)). Don't use a `COPILOT_MCP_` prefix: those secrets reach MCP servers only, not the shell the recipes run in. Actions and Codespaces secrets are not passed to the agent.
2. **Network:** Settings → Copilot → Internet access → Custom allowlist → add `app.fossa.com` ([docs](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/customize-the-agent-firewall)). Without it the agent's firewall blocks every API call. The change applies to new sessions only, so start a new one after adding it. If the agent will also run `fossa analyze` (below), add `analysis.fossa.com` and `s3.us-east-1.amazonaws.com` too: the CLI uploads through them ([fossa-cli network requirements](https://github.com/fossas/fossa-cli/blob/master/docs/walkthroughs/proxy-configuration.md#network-connectivity)). The S3 entry opens all of that region's S3 to the agent; skip it if your security team won't allow that, and keep the agent to the API recipes. Self-hosted FOSSA instances use their own hosts.

The recipes need `curl` and `jq`. Both are on GitHub's Ubuntu Actions runner image; GitHub doesn't document the Cloud sandbox's tool set, so if a session there reports `jq: command not found`, start the session on **Actions** instead. To have the agent run `fossa analyze` too, choose **Actions** and install the CLI with setup steps: these run only in Actions sessions, never in a Cloud sandbox. Put them in `.github/workflows/copilot-setup-steps.yml` on the default branch ([docs](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/customize-the-agent-environment); the job must be named `copilot-setup-steps`, and the firewall does not apply to setup steps):

```yaml
name: Copilot Setup Steps
on: workflow_dispatch
jobs:
  copilot-setup-steps:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - run: curl -H 'Cache-Control: no-cache' https://raw.githubusercontent.com/fossas/fossa-cli/master/install-latest.sh | bash
```

## Auth setup (one time)

1. Create a FOSSA API token: app.fossa.com → Settings → Integrations → API. Use a **full** token (push-only tokens can upload builds but cannot read issues/reports).
2. Make it available to your agent as `FOSSA_API_KEY` (for Copilot cloud agent, use the Agents secret above instead):

```bash
export FOSSA_API_KEY=<your token>       # e.g. in ~/.zshrc, or your CI secret store
```

The skill never asks you to paste the token into chat; recipes read it from the environment. Tokens are scoped to your user + organization.

## What's inside

```
fossa/
  SKILL.md                       # overview: auth, locators, conventions, workflow index
  references/
    scanning.md                  # creating scans: CLI analyze, Quick Import, container images
    sbom-import.md               # importing an SBOM file as a FOSSA project
    scans-and-issues.md          # scan status polling, listing + ignoring issues
    reports.md                   # attribution reports, SBOMs (CycloneDX/SPDX), dependency lists
    license-corrections.md       # project corrections, license conclusions — and which one you want
    dependency-fixes.md          # re-resolve, remap wrong locators, fossa-deps, user-defined deps
    packages.md                  # package index lookup, registry probes, locator grammar
    snippets.md                  # reviewing copied-OSS-code snippet matches
    package-blocking.md          # Package Index browsing, block/unblock packages
    policies-and-projects.md     # policies, project settings, teams & users, release groups
plugins/
  fossa-pr/                      # plugin for Claude Code and Codex: FOSSA issues on a pull request
.github/
  workflows/validate.yml         # CI: `validate` (the lint below) + `fossa-pr-mcp` (the plugin's node --test suite)
  scripts/validate_skills.py     # lints SKILL.md frontmatter (name, description, license, no install metadata), named references, JSON manifests
```

## Plugin: fossa-pr (Claude Code and Codex)

Not yet tested with GitHub Copilot: Copilot users get the `fossa` skill above, which covers the same API work without the pane.

`plugins/fossa-pr` shows the FOSSA issues on a GitHub pull request, for example when the FOSSA CI check fails. It marks the issues the PR brought in, and lets you explain, fix, ignore, or request a fossabot upgrade PR for eligible dependency vulnerabilities, without opening the FOSSA web app. In Claude Code it opens a pane with buttons; in Codex Desktop it shows a widget.

It runs a small local MCP server with no dependencies (Node 22.18 or later). The server uses your full FOSSA API token and your `gh` login, and paces and caches its calls to FOSSA.

```bash
# Claude Code
claude plugin marketplace add fossas/fossa-skill
claude plugin install fossa-pr@fossa

# Codex
codex plugin marketplace add fossas/fossa-skill
codex plugin add fossa-pr@fossa
```

See [plugins/fossa-pr/README.md](plugins/fossa-pr/README.md) for setup, what each button does, and the limits.

## Status of this skill

This skill is provided informally by FOSSA folks to help you get value from FOSSA + your AI agent today. It is not a supported FOSSA product surface. It rides on FOSSA's existing REST API — endpoints marked **documented** in the skill are covered at [docs.fossa.com](https://docs.fossa.com/docs/api-documentation); the rest are the same stable endpoints FOSSA's own UI and CLI use, but they can change without notice. An official, supported MCP integration is on FOSSA's roadmap; this skill is the bridge until then, and the workflows it teaches will map cleanly onto that integration when it lands.

Questions, corrections, or "it would be great if it could also…" — tell your FOSSA contact.
