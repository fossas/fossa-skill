# Package Index and blocking packages

The Package Index ("Package Observability") is the org-wide view of every package in use — and the surface for **blocking** packages or versions so their use raises issues.

**What a block really is**: an org-scoped `blacklisted_dependency` rule written onto **quality policies**. Understanding that explains everything downstream: where it shows up, when it takes effect, and how to undo it.

Gating: the whole family needs the Package Index entitlement (403 without it); block writes additionally need quality policies enabled.

## Reading the index — documented ("Package Observability")

```
GET /api/packages?count=50&page=1          # paginated {data:[{locator,title,numberOfProjects,blockedVersionCount}],count}
GET /api/packages/package-summary          # {count, lastCacheDate}
GET /api/packages/{url-encoded package locator}            # one package's metadata
GET /api/packages/{package}/versions       # per-version blockedProjectCount, vulnSummary, licenses
GET /api/packages/{package}/versions/{version}/projects
GET /api/packages/{package}/versions/{version}/vulnerabilities
```

- Package locators are **version-less** (`npm+lodash`), URL-encoded in paths.
- Filters on the list: `packageName` (partial), `depth[]` (direct|transitive), `labels[]`, `projectName`, `sources[]`, `visibility[]`, `blockTypes[]` (has_blocked_packages|no_blocked_packages), `cve`, `cwes[]`, `fixTypes[]`, `severities[]`, `teamIds[]` (team ids, intersected with the teams the caller may view; the literal `teamIds=null` means projects in none of those teams — `modules/PackageCacheManager/reader.ts:157-185`, develop `e18a8e2369`), `locators[]`, `sort` (match|alphabetical|usage; pages are tie-broken by locator since FOSSA `2411ba551f` (`reader.ts:450-455`), so a sorted walk no longer repeats or skips a package). Page cap 50.
- **The index is a cache** — check `lastCacheDate` (ISO string; the key is omitted when no cached package rows are visible to the caller — before the first cache build, or when project RBAC hides every project from a scoped key — `modules/PackageCacheManager/reader.ts:1337-1344` (re-pinned to develop `e18a8e2369` on 2026-12-10: the reader's team join was replaced by a team filter that applies only when `teamIds[]` is sent, FOSSA `2411ba551f`, 2026-12-08; same `lastCacheDate` semantics), `routes/organizationPackages/index.ts:128`, `shared/organizationPackages/response.ts:161-164`; FOSSA develop `5a248a1963`, 2026-10-28) before treating counts as current (blocked counts, however, are computed live from the rules).

## Blocking a package — informal (what the UI calls)

```
POST /api/packages/{url-encoded package locator}/rules
```

```json
{ "policyIds": [12345], "versions": "ALL" }
```

- `versions`: `"ALL"` (one all-versions rule; replaces any single-version rules for that package) or `["4.17.20", "4.17.21"]` (one rule per version; **additive and idempotent**). Since FOSSA `aad21173a9` (2026-12-04) the body is validated: at most 1000 `versions` of at most 256 characters each and at most 100 `policyIds`, else 400 (`packageRulesBodyValidator`, `routes/organizationPackages/validators.ts:20-28`, parsed at `routes/organizationPackages/index.ts:363`, develop `c780b643a8`). To block more than 1000 specific versions, split them across several requests (rules are additive, but each request is its own transaction, so the set is not all-or-nothing); do not switch to `"ALL"` unless you mean to block every version, including the ones you did not list. Within one request the listed policies are written in a single transaction — if one fails, none changes (`modules/PolicyManager/index.ts:704-723`). Code-traced, not live-probed (write path).
- `policyIds` must be **your org's QUALITY policy ids** (resolve via `GET /api/policies`, filter `type == "QUALITY"`). Pass only your own quality policy ids: since FOSSA `6b69d141ef` (2026-10) the route loads the policies through the caller's Edit scope, and since CORE-7726 (FOSSA `b5b78b1197`; code at develop `b51a25a5a1`) it also discards any that are not `QUALITY` — an id that is missing, another org's, one you can't edit, or a licensing/security policy makes the whole call **404 `Could not find quality policies <the refused ids>, or you do not have permission to edit them.`** (`routes/organizationPackages/index.ts:427-441`) — nothing is written in that case. Ids may be sent as numbers or numeric strings (`parseIntegerId`, `:427`).
- Each write creates a new policy version (audit-logged).

## What happens after a block

1. **Package Index counts update immediately** (computed live from rules).
2. **Issues arrive on the next scan, not instantly** — blocking via this packages route does not trigger rescans; each revision picks up the `blacklisted_dependency` quality issue on its next build/issue-scan. Don't report "no issue appeared" as a failed block — check again after the project next scans. (Unblocking via the policy-rules DELETE below is different: that route DOES auto-queue an org-wide issue rescan.)
3. The rule bites every project whose **effective** quality policy carries it (project's quality policy, else the org default) with quality scanning enabled.
4. Once the issue exists, `fossa test` fails the revision like any other issue — that's the CI gate.

## Unblocking

There is no unblock endpoint in the packages namespace — remove the rule from the quality policy:

```
DELETE /api/policies/{policyId}/rules
```

with body `{"ruleIds": [ ... ]}` — find the rule ids by reading the policy (`GET /api/policies/{id}`) and matching `blacklisted_dependency` rules for your package locator.
