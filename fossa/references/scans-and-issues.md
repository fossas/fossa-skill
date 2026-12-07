# Scan status and issues

## Is my scan done?

Scans are produced by the FOSSA CLI (`fossa analyze -p <project> -r <revision>`) or the GitHub/Quick-Import integrations; small projects often finish before your first poll, so poll immediately rather than sleeping first. "Done" has three stages, each with its own endpoint. `{REV}` = URL-encoded revision locator (`custom+1234/my-project$main`). These are the same endpoints the official `fossa` CLI polls for `fossa test` — stable for years, but not in the published API spec.

**Stage 1 — analysis/build finished:**

```
GET /api/cli/{REV}/latest_build
```

Response: `{ "id": …, "task": { "status": "SUCCEEDED" | "FAILED" | "CREATED" | "ASSIGNED" | "RUNNING" }, "error": … }`. Poll until `SUCCEEDED` (or `FAILED` — surface `error` to the user).

**Stage 2 — issue scan finished (this is what `fossa test` gates on):**

```
GET /api/cli/{REV}/issues
```

Response: `{ "count": N, "status": "WAITING" | "SCANNED", "issues": […] }`. Poll while `WAITING`. When `SCANNED`, `count` > 0 means policy-flagged issues exist. Note: **push-only tokens get counts but not issue details** — use a full token to read the issues themselves.

**Stage 3 — dependency cache ready (only needed before pulling reports):**

```
GET /api/cli/{REV}/dependencies-cache/status
```

Response: `{ "status": "WAITING" | "READY" }`. Generate attribution reports only after `READY` — earlier pulls can be incomplete.

Polling recipe (the CLI's own cadence is a few seconds between polls; be patient — large scans take minutes):

```bash
REV=$(enc 'custom+1234/my-project$main')
while :; do
  S=$(curl -s -H "Authorization: Bearer $FOSSA_API_KEY" \
    "https://app.fossa.com/api/cli/$REV/issues" | jq -r .status)
  [ "$S" = "SCANNED" ] && break
  sleep 10
done
```

## Listing issues (dashboard-grade filtering) — documented

```
GET /api/v2/issues?category={licensing|vulnerability|quality}&count=100&page=1
```

- **`category` is required** — omitting it is a 400 validation error.
- **Per-project issue counts, the easy way**: `GET /api/v2/projects?title={name}` returns each project with inline counts — `"issues": {"total", "licensing", "security", "quality"}` — one call (live-verified).
- Scope the list server-side with `scope[type]=global|project|releaseGroup` (same scoping the FOSSA UI's issues page URL carries): `project` takes the **URL-encoded project locator** as `scope[id]`, optionally narrowed with `scope[revision]=` the **bare revision string** — the part after `$`, e.g. `scope[revision]=2.2.1`, not the full revision locator (both live-verified; passing the full locator gets a 404 `Project revision not found: {project}${project}${revision}`, because the server joins the two itself); `releaseGroup` takes numeric `scope[id]` + `scope[release]` — an "expected number, received NaN" validation error means your params matched that numeric branch (or `ids[]`/`teamId`), not that locators are unsupported. Those ids, and `scope[releaseScanId]` / `scope[revisionScanId]` when sent, must be **positive integers**: `0` is a 400 (`Validation error: Invalid string: must match pattern /^[1-9]\d*$/ at "id" or Invalid input: expected number, received string at "id"`) rather than a silent "latest scan" fallback, while an empty `scope[releaseScanId]=` / `scope[revisionScanId]=` is treated as absent (`scopeValidator` and `optionalScanId`, `modules/IssueManagerV2/utils/validate.ts:137-174` at develop `6c34852493`; live-verified 2026-11-12 on org 32098: the `0` case and an empty `revisionScanId`). Filter by `status`, `severity` (e.g. `severity[]=critical`), package managers, labels, dates; `sort` supported.
- Response: `{ "issues": [ { "id", "type", "source", "projects", "statuses", "license", "createdAt", "url", … } ], "total": … }`. `source` is the offending dependency; `projects` is where it appears.
- **A 202 response means the underlying scan is still running** — this endpoint tells you to come back, it is not an error.
- `csv=true` streams the same result as CSV — handy for handing a triage sheet to a human.
- Single issue: `GET /api/v2/issues/{issueId}?category={licensing|vulnerability|quality}` — **`category` is required here too** (`routes/issuesV2/index.ts:1298-1305` at develop `6c34852493` runs the same `Validate.category` as the list; without it: 400 `Validation error: Invalid option: expected one of "licensing"|"vulnerability"|"quality" at "category"`; with the _wrong_ category the issue is simply 404 `Issue not found`, so a 404 means "not that category or not in this org", not necessarily "deleted" — try the other two before concluding). `scope[...]` is optional and narrows the same way as on the list. Live-verified 2026-11-02 on org 32098.
- **The list body has NO total count** — count via `GET /api/v2/issues/statuses` (same category/scope/filter params) → `{"issues": {"active", "ignored"}, "revisions": {...}}`; `issues` = issue instances, `revisions` = affected packages (different numbers — pick deliberately).
- Filters nest under `filter[...]`: `filter[severity][]` (critical|high|medium|low|unknown), `filter[hasFix][]` (has_fix|no_fix), `filter[type][]`, `filter[depths][]` (direct|deep), `filter[containerLayers][]` (**`baseLayer`|`otherLayer`** — note the deps endpoint spells the same idea `layerDepth[]=base|other`), `filter[packageManagers][]`, `filter[search]`, `filter[foundAfter]`/`filter[foundBefore]`, `filter[epss][...]`, CVSS vector filters, `filter[ignoreReason][]`. Values within one key OR; keys AND.
- **Do NOT use `filter[projectLabels][]` or `filter[licenses][]` here — they are silently ignored** (accepted, stripped, results unfiltered; verified at source). License-dimension counts come from `/api/v2/issues/license-list`; label-scoped counting goes through the projects API.
- **Date filters must be ISO 8601** (`2026-07-01` or `2026-07-01T00:00:00Z`). Since CORE-7134 (FOSSA `a0178e0d4c`, 2026-09-16) `filter[foundBefore]`/`filter[foundAfter]` are checked with `parseISO` and anything else is `400 Invalid foundBefore filter: expected an ISO 8601 date-time, got "…"` (`modules/IssueManagerV2/utils/validate.ts:260-268`, applied to every list/statuses/csv read via `filter()` at `:275-277`). US-style `07/01/2026` used to be accepted and garbage used to 500; live-verified 2026-10-01: both now 400, both ISO forms 200.
- Pagination: `count` default 20, silently clamped to [5, 1000]; loop pages (no total in body — see `/statuses` above).

Issue `type` values you'll meet in licensing work: `unlicensed_dependency` (no license found), `policy_flag` (license denied by policy), `policy_conflict`. Fixing `unlicensed_dependency` properly = give the dep a license (see `license-corrections.md`), not ignoring it.

## Ignoring / unignoring issues — documented

Bulk mutation endpoint (this is what the dashboard's ignore button calls):

```
PUT /api/v2/issues/?category={category}&ids[]={issueId}
```

**The body is the bare action; the target selection goes in the query string** (`category` is required there, like the list endpoint):

```json
{ "type": "ignore", "notes": "…" }
```

```bash
curl -s -X PUT -H "Authorization: Bearer $FOSSA_API_KEY" -H "Content-Type: application/json" \
  "https://app.fossa.com/api/v2/issues/?category=licensing&ids[]=10122069" \
  -d '{"type":"ignore","notes":"why this is being ignored"}'
```

- `type`: `"ignore"` | `"unignore"` (also `"issueException"` for exception rules).
- **`issueException` rules carry their own reach, `ignoreScope`**, separate from the query `scope` (body: `packageScope` `SELECTED_VERSION`|`ALL_VERSIONS`, `ignoreScope`, optional `expiresAfter` `YYYY-MM-DD`, `reason`/`notes`; `ExceptionAction`, `shared/issuesV2/request.ts:152-193`). `ignoreScope` values: `PROJECT`, `RELEASE_GROUP`, `PROJECT_AND_RELEASE_GROUPS` (the project plus every release group containing it), `POLICY` (licensing only), `ORGANIZATION`, and, since 2026-11-10 (CORE-7694, FOSSA `a1712e6f4a`), **`RELEASE_GROUP_AND_PROJECTS`**: the release group **plus the projects in its latest release**. That last one is a moving target. It is re-synced whenever the group's latest release is scanned and when a release is deleted through the single-release `DELETE` (the bulk release delete does not re-sync; see `policies-and-projects.md`), so projects that join the latest release get the ignore and projects that leave it are unignored (`syncReleaseGroupAndProjectsExceptions`, `modules/IssueManagerV2/IssueExceptionService/index.ts:595-599`, called from `modules/issue_scanners/index.ts:1341-1355` and `routes/projectGroups.ts:1320-1325`; match query `modules/IssueManagerV2/IssueExceptionService/query.ts:327-344`). The ignore lands on each such project's instance, not only the release-group row. Creating one needs Resolve on that release group **and** org-wide Resolve on projects for the category, since the project set changes later (`validateReleaseGroupAndProjectsExceptionPerms`, `IssueExceptionService/rbac.ts:130-145`, 403 otherwise). Send it with `scope[type]=releaseGroup&scope[id]=…&scope[release]=…`. The query scope is what narrows the issues the rule's condition is built from (`IssueExceptionService/query.ts:60-61`). Without it, an issue that sits in several release groups yields one exception per group. Any `issueException` needs a **premium** org (403 `Feature requires "premium" subscription access level.`, `routes/issuesV2/index.ts:767-774`). Line refs in this bullet are at develop `87288ba3ef`. Code-traced only. This run did not live-verify it (no writes).
- **`reason` is an enum, not free text — put your prose in `notes`.** The server (validation added Aug 2026, CORE-7134) rejects any ignore whose `reason` is not one of: `Fixed`, `Under_investigation`, `incorrect_data_found`, `other`, or the VEX "not affected" set `Component_not_present`, `Inline_mitigations_already_exist`, `Vulnerable_code_cannot_be_controlled_by_adversary`, `Vulnerable_code_not_in_execute_path`, `Vulnerable_code_not_present` (case-sensitive; `400 Invalid reason` otherwise). Omitting `reason` is fine. The four auto-ignore reasons (`non_concluded_policy_auto_ignore`, `dependency_not_distributed_auto_ignore`, — since 2026-09-24, FOSSA `9c986d1224` — `linking_obligation_not_triggered_auto_ignore`, "Linking does not trigger license obligation", and — since 2026-11-23, FOSSA `5a789889ee` — `codebase_not_network_accessible_auto_ignore`, set on vulnerability issues only) are read-only: FOSSA sets them itself and rejects them on write (`AutoIgnoreReasons`, `shared/issuesV2/common.ts:281-286` at develop `c780b643a8`; the write gate is `modules/IssueManagerV2/utils/validate.ts:118`).
- **Reading why an issue is ignored**: each `projects[]` entry of an ignored issue carries `ignoredKind.ignoreType` = `manual` | `issueException` | `autoIgnore` | `securityAgent` (plus `ignoredReason` text, `ignoredNote`, `ignoredBy`). `securityAgent` (added 2026-11, BOT-1593) marks an ignore made by FOSSA's Security Agent rather than a person: `ignoredBy` reads `Security Agent`, and an issue-exception match still wins over it (`IgnoredKind`, `shared/issuesV2/common.ts:397-404`; assigned in `modules/IssueManagerV2/categories/raw/hydrate.ts:672-695` at develop `87288ba3ef`; code-verified, not seen live yet). The route that records those ignores (`POST /api/security-agent/projects/{projectId}/issues/{issueId}/actions`) is internal and accepts only org-scoped service credentials (`routes/securityAgent/index.ts:13-15`), so an API token cannot call it; ignore with the bulk `PUT` above. What the agent did is readable, though: `GET /api/security-agent/actions?limit=25` (added by FOSSA `f8fb504ebe`, 2026-12-02; `routes/securityAgent/index.ts:47-58` at develop `c780b643a8`) takes a user's full API token and returns `{ entries: [...], nextCursor }`; optional `action=ignore|unignore`, `projectLocators` **or** `releaseGroupIds` (not both), `limit` 1-100 (default 25) and `before={nextCursor}` to page (`securityAgentActionsQueryValidator`, `shared/securityAgent/request.ts:32-41`). It needs the organization's Security Agent feature and a premium plan; live-verified 2026-12-07 on an org without the feature: 403 `securityAgent is not enabled in this organization.` — the entry shape is code-traced, not seen live. `autoIgnore` means a policy setting (Intelligent Auto Ignore, "dependency not distributed", the linking-obligation rule, or the codebase-not-network-accessible rule for vulnerabilities) suppressed it, not a person — `ignoredBy` is null. `filter[ignoreReason][]` accepts the auto-ignore values too, so you can list exactly the auto-ignored set (live-verified 2026-10-01: `filter[ignoreReason][]=linking_obligation_not_triggered_auto_ignore` → 200 on both the list and `/statuses`).
- **Blast radius — an issue id spans projects.** A v2 issue id aggregates every instance of that issue across your org (`statuses: {"active": N, "ignored": M}` counts them). An `ids[]`-only ignore flips **all instances org-wide** — the response's `count` tells you how many it touched (live-verified: one id, 49 instances, all flipped). To suppress only one project's instance, add `scope[type]=project&scope[id]={url-encoded project locator}` to the query (verified: `count: 1`, other projects untouched). `scope.type` on the mutation accepts `project`, `global`, or `releaseGroup` — `revision` is not a scope type (narrow a project scope with `scope[revision]` instead).
- **Always target explicit `ids[]` you have read first.** Omitting `ids[]` targets _everything matching the query filters_ — powerful for "ignore all issues from this dep across projects," dangerous when the filter is broader than you think. Read the list with the same query, show the user the count, then mutate.
- Ignoring an issue suppresses it; it does not fix the underlying data. If the real problem is a wrong/missing license, correct the license instead — the issue then clears on rescan with the data actually right.

## Verify after mutating

Re-run the same `GET /api/v2/issues` query and confirm the count moved as expected. Issue state changes are fast (unlike license-correction rescans, which queue — see `license-corrections.md`).
