# Correcting licenses in FOSSA

FOSSA has **three distinct mechanisms** for fixing license data. Picking the wrong one is the most common failure in this workflow — they have different scopes, different permissions, and different effects on issues.

| Mechanism                   | Scope                                      | Clears `unlicensed_dependency` issues? | Permission                                        |
| --------------------------- | ------------------------------------------ | -------------------------------------- | ------------------------------------------------- |
| **Project correction**      | one package, within one project            | **Yes** (with `parentRevisionLocator`) | project Edit                                      |
| **License conclusion**      | one package revision, org-wide (or global) | **No** (see below)                     | broad project-edit rights (org admin in practice) |
| **User-defined dependency** | replaces an unresolvable dep entirely      | Yes (old dep gets ignored)             | project Edit                                      |

## 1. Project correction (the UI "Edit" modal mechanism)

Corrects the license (and optionally copyright, title, URL, text) of a dependency **as seen by one of your projects**. This is what the FOSSA web UI does when you edit a dependency's license, and it is the reliable way to both fix the data _and_ clear licensing issues.

```
PUT /api/projects/{projectLocator}/correction      # informal (what the UI calls); not in the published spec
```

- `{projectLocator}` is the dependency's locator **without** the `$revision` part, URL-encoded. For `mvn+com.example:widget$1.2.3` use `mvn%2Bcom.example%3Awidget`.
- Body:

```json
{
  "licenses": [
    [
      {
        "licenseId": "MIT",
        "copyright": "Copyright (c) 2020 Example Authors",
        "url": "https://github.com/example/widget/blob/main/LICENSE",
        "ignored": false
      }
    ]
  ],
  "parentRevisionLocator": "custom+1234/my-project$my-revision"
}
```

- `licenses` is an **array of arrays** (license groups; deps with multiple licenses get one entry per license).
- `parentRevisionLocator` = the locator of **your project revision** that imports this dependency. Including it queues an issue rescan of that revision — this is how existing licensing issues clear **without re-running a full scan**. Omit it and the data updates but stale issues linger until the next scan. It must be a revision you can view (your organization's, or a public project's): otherwise the create, update and reset all fail with 403 `You are not permitted to rescan this revision.` before anything is written (FOSSA `71b253ff38`, no ticket, tag 4.37.9; `modules/ProjectCorrectionManager/index.ts:302`, `:399`, `:470`, check at `:765-769`, develop `5442850478`) — so a typo in the locator now fails loudly instead of queueing nothing.
- **Trap — the `licenses` array replaces the whole corrected set.** There is no partial merge: whatever array you send becomes the correction. And a _first-time_ write that omits `licenses` creates an **empty** correction that hides all of the dependency's detected licenses. Always send the complete `licenses` array you want to end up with.

Verify the write (always read back):

```bash
curl -s -H "Authorization: Bearer $FOSSA_API_KEY" \
  "https://app.fossa.com/api/revisions/{url-encoded-full-locator}" \
  | jq '.project.projectCorrection.correctedLicenses'
```

Issue clearance after a correction is **asynchronous** — the rescan runs on a queue. Observed latency in production: roughly 45–70 minutes. Poll the issues endpoint (see `scans-and-issues.md`) rather than assuming failure.

## 2. License conclusion (org-wide assertion)

Asserts a concluded license for a package revision across your whole organization — the SPDX "concluded license" concept. Good for bulk cleanup of packages FOSSA resolved but has no license data for (e.g. internal rebuilds, packages missing from public metadata).

```
PUT /api/license-conclusions/conclude      # documented in the published spec
PUT /api/license-conclusions/unconclude    # inverse, same body shape (documented)
DELETE /api/license-conclusions/{url-encoded-dependency-locator}   # body {scope, scopeId} (informal)
```

Body (essentials): `dependencyRevisionLocator`, the concluded `licenseId`, and a `scope` object whose `scope.scope` is one of `project`, `revision`, `release_group`, `release`, `organization`, `global`, lower-case: these are the `RevisionLicenseConclusionScope` enum values (`shared/model-typings/revisionlicenseconclusion.ts:3-10`), and the body validator matches with one `z.literal(...)` per scope (`routes/licenseConclusions/validators.ts:30-63`; the `DELETE` route's `z.enum` at `licenseConclusions.ts:366-372` takes the same values except `global`; the published examples in `docs/swagger/paths/licenseConclusions/conclude.yaml` are lower-case too). An upper-case `PROJECT` fails the whole union with a 400 whose issues list `expected "project" at "scope.scope"` (live 2026-11-05, org 32098). `organization` is the normal choice; each scoped variant also carries the scope's id (`projectLocator`; `projectLocator` + `revisionLocator`; `releaseGroupId`; `releaseGroupId` + `releaseId`; `organizationId`). Since CORE-7665 (FOSSA `b531750893`, 2026-10) the scope's target is resolved inside your organization before anything is written: a `projectLocator` / `revisionLocator` that is not one of your org's projects, or a `releaseGroupId` / `releaseId` from another org, answers **404** (`Project not found` / `Release group not found` / `Release not found` — `routes/licenseConclusions/licenseConclusions.ts:88-116` → `modules/LicenseManager/conclusionTargets.ts:10-35`), and the ids the server derives from the authorized target win over anything you put in the body.

**Promote a local conclusion to the whole organization** — optional `replaceScope` (**documented**, CORE-7665, FOSSA `3a51a8b60e`, 2026-10-12): only valid when `scope.scope` is `organization` (otherwise 400 `replaceScope is only allowed with the organization scope` — `routes/licenseConclusions/validators.ts:81-84`). Send the project/revision/release-group/release scope the conclusion currently lives at; the organization row is seeded from the licenses concluded _there_ (`licenseConclusions.ts:195`, `seedScope` in `modules/LicenseManager/conclusions.ts:393`, read at `:419`), and that scope's own rows are deleted in the same transaction so the org conclusion shows through — a `revision` replaceScope also removes its project's row, a `release` one also removes its release group's (`getOutrankingScopes`, `licenseConclusions.ts:118-143`; transaction `:246-252`). Without `replaceScope`, an org-scope conclude leaves any project/release-group conclusion in place and that one keeps outranking the org's (priority ladder below).

**`conclude` appends, `unconclude` removes, neither replaces.** The upsert reads the licenses already concluded at the scope (`seedScope ?? scope`), adds or deletes the one `licenseId` in that set, and writes the whole set back (`modules/LicenseManager/conclusions.ts:417-435`, written at `:446` / `:462`; code at FOSSA master `b0c4f460cf`, 2026-11-04). That read is the same priority-ladder query the read-back uses, so the first write at a scope that has no row of its own starts from whatever is effective there (for a revision or release scope its parent project or release-group row, then the organization row, then global, then, on a `legalAgent`-flagged org, a Legal Agent scoped row at priority 1, then the one base row, `scope IS NULL`, priority 0 (`:119-126`): FOSSA's standard row, or on a flagged org the Legal Agent's own base row, with no fallback between them (`:144-146`, `:231-232`; see "Read-back shape" below)), i.e. the set the read-back would show at that scope. So "replace X with Y" is two calls with the same scope object: `conclude` Y, then `unconclude` X; otherwise you ship `X AND Y`. Live 2026-11-05, org 32098, `mvn+jakarta.activation:jakarta.activation-api$2.1.4`, base `["GPL-2.0-with-classpath-exception"]`: `conclude` `BSD-3-Clause` at `{"scope": "project", "projectLocator": …}` → HTTP 201 with `concludedLicenses: ["GPL-2.0-with-classpath-exception", "BSD-3-Clause"]`, and the SPDX export rendered `licenseConcluded: GPL-2.0-only WITH Classpath-exception-2.0 AND BSD-3-Clause`; `unconclude` the GPL id at the same scope → `["BSD-3-Clause"]`.

```bash
# replace X with Y at project scope: two calls, same scope. --fail-with-body (curl >= 7.76) fails the call on a 4xx
# and still returns the body, so a validator issues list reaches stderr; the && keeps a failed conclude from
# running the unconclude. Works in bash and zsh.
DEP='mvn+jakarta.activation:jakarta.activation-api$2.1.4'
PROJ='custom+1234/my-project'
concl() {
  local out rc
  out=$(curl -s --fail-with-body -X PUT -H "Authorization: Bearer $FOSSA_API_KEY" -H 'Content-Type: application/json' \
    "https://app.fossa.com/api/license-conclusions/$1" \
    -d "$(jq -cn --arg dep "$DEP" --arg lic "$2" --arg proj "$PROJ" \
          '{dependencyRevisionLocator:$dep, licenseId:$lic, scope:{scope:"project", projectLocator:$proj}}')") \
    || { rc=$?; echo "$1 $2 failed (curl exit $rc)" >&2; printf '%s\n' "$out" >&2; return 1; }
  printf '%s\n' "$out" | jq -c .concludedLicenses
}
concl conclude BSD-3-Clause && concl unconclude GPL-2.0-with-classpath-exception
# → ["GPL-2.0-with-classpath-exception","BSD-3-Clause"]
# → ["BSD-3-Clause"]
```

**The `licenseId` is stored as you send it** (`licenseId: z.string()`, `validators.ts:62`, `:79`; the set add at `conclusions.ts:432`): nothing on the write consults FOSSA's license table (section 3), and each export then decides what to do with an id it does not know. SPDX resolves a conclusion through the dependency's own license mapping first, swaps a deprecated id for its modern form (`GPL-2.0-with-classpath-exception` → `GPL-2.0-only WITH Classpath-exception-2.0`, as in the receipt above), passes anything else through verbatim **iff** it is a valid SPDX id or expression, and otherwise collapses the whole `licenseConcluded` to `NOASSERTION`; several conclusions are joined with `AND`, space-separated (`getSpdxLicenseConcluded`, `modules/ReportService/spdxShared/licenseResolution.ts:203-234`; `isSpdxLicenseIdOrExpression`, `modules/ExportManager/utils/spdxLicenses.ts:34-36`; the field is filled from the concluded set whenever the `ConcludedLicense` column is on, `modules/ReportService/spdx/buildSpdxPackages.ts:137-142`). Live 2026-11-05: `GPL-2.0-only WITH Universal-FOSS-exception-1.0`, concluded as-is, came back verbatim in `licenseConcluded`. CycloneDX has no concluded field of its own. `buildLicenses` loops over the dependency's declared and discovered group licenses only and marks one `acknowledgement: concluded` only on an exact `licenseId` string match with the concluded set (`modules/ReportService/cycloneDx/buildCycloneDxComponents.ts:128-149`), so a conclusion whose id is not literally one of the dependency's own ids, e.g. `LGPL-2.1-or-later` on a dependency that declares `LGPL-2.1-only`, or an SPDX-form expression where FOSSA stores the dependency's own id lowercase, does not appear in CycloneDX at all; only SPDX `licenseConcluded` carries it. Live 2026-11-05, same exports: mysql-connector-j concluded `GPL-2.0-only WITH Universal-FOSS-exception-1.0` → CycloneDX shows the dependency's own `{"name": "gpl-2.0 WITH universal-foss-exception-1.0"}`, unmarked; hibernate-core concluded `LGPL-2.1-or-later` → CycloneDX shows `LGPL-2.1-only`, unmarked; SPDX `licenseConcluded` carries both. The `name`-versus-`id` shape is a property of the dependency's group license ids, not of conclusions: an id the CycloneDX library does not know as an SPDX id (that lowercase expression, say) is written as a named license, `{"license": {"name": …}}`, and a known one as `{"license": {"id": …}}` (`makeDisjunctive`, `:143-145`).

Two things to know **before** you use conclusions:

- **Conclusions do not clear `unlicensed_dependency` issues.** FOSSA's unlicensed-dependency scanner tests the dependency's license list, and org-scope concluded licenses are carried in a separate field the scanner ignores. If your goal is "make these 22 unlicensed-dependency issues go away," use project corrections (mechanism 1). Conclusions are the right tool when the goal is org-wide license _data_ (reports, SBOMs, policy evaluation).
- **Read-back gotcha:** org-scope conclusions do **not** appear in the v1 dependencies list (`GET /api/revisions/{REV}/dependencies`). Read them back through the **v2** dependencies list of a revision that uses the dependency — each entry carries a `conclusions` object once the organization has the concluded-license feature (`routes/dependenciesV2/index.ts:76-81` → `isLicenseConcludedEnabled`; the hydrator reads at that revision's scope, `modules/LicenseManager/hydrateLicenseForDependencies.ts:156-168`, so org rows arrive via the priority ladder below). Filter to the one dependency with `exactLocators[]`:

```bash
curl -sg -H "Authorization: Bearer $FOSSA_API_KEY" \
  "https://app.fossa.com/api/v2/revisions/{url-encoded-REV}/dependencies?exactLocators[]={url-encoded-dependency-locator}" \
  | jq '.dependencies[0].conclusions'
# same object on the single-dependency read: GET /api/v2/revisions/{REV}/dependencies/{DEP} → .dependency.conclusions
```

⚠ The older read-back `GET /api/v2/revisions/{dependency-locator}/correction/conclusions` now answers **404 `Project not found`** for any locator that is not one of your org's own projects — since CORE-7665 (FOSSA `b531750893`) it asserts the locator's package is an org project before reading (`routes/revisions/correctionsV2.ts:223-231` → `conclusionTargets.ts:10-15`). Live-verified 2026-10-15 on org 32098: `mvn+junit:junit$4.13.2` and a `deb+…` dependency both 404; the same dependency read through the v2 list above returns its `conclusions`. Only use that route with one of your own revision locators.

- **Read-back shape**: `{ "scoped": { "licenses", "lastEditedBy", "updatedAt", "scope", "hasOrganizationConclusion" }, "base": { "licenses", "justification", … } }` (**documented**: `docs/swagger/schemas/conclusionData.yaml`). `base` is FOSSA's automated conclusion (or a FOSSA-admin _global_ override when one exists) with its justification; `scoped` is the highest-priority conclusion visible at the requested scope **falling back to base** — so `scoped == base` does not prove no human conclusion exists. The discriminator is `scoped.scope`: `null` = fell back to the automated row, `global` = FOSSA admin, anything else = a conclusion at that scope (source: `modules/LicenseManager/conclusions.ts:50-194` (query) and `:234-336` (read), priority ladder automated < global < organization < project/release_group < revision/release — the `CASE … END as priority` at `:119-126`; line anchors re-pinned to FOSSA `787cf526f1` on 2026-10-15). `scoped.hasOrganizationConclusion` (CORE-7665, FOSSA `3a51a8b60e`) is `true` when the organization has its own _user_ conclusion for the dependency revision even if a project/release-group row outranks it here; it is only present on project, revision, release-group and release reads, never on org or global ones, and correction side-effect rows do not count (`conclusions.ts:201-222`, `:303`, `:324`). Live 2026-10-15 on a 25-dependency page: every entry carried the field, `false` throughout. It is **absent** (along with `scope`) when the dependency has no conclusion rows at all — the empty fallback is `{ "scoped": { "licenses": [], "lastEditedBy": null, "updatedAt": null }, … }` (live 2026-10-15 on a revision with no rows) — so treat a missing field as `false`. One caveat on organizations with the `legalAgent` feature flag (CORE-7657, FOSSA `b68ad49543`, 2026-09-29): FOSSA's Legal Agent keeps its own `is_legal_agent` conclusion rows, which rank between automated and global (`:122`) and are filtered out for every org without the flag (`:173-187`); a human upsert or delete never touches them (`isLegalAgent: false` at `:481`, `:515`), and a reset of a project correction leaves them in place (`modules/ProjectCorrectionManager/index.ts:421-429`). The read-back exposes the flag since CORE-7840 (FOSSA `7fff7bcbcf`, 2026-11-17): `scoped.isLegalAgent` is `true` when the winning scoped row is the Legal Agent's — a restatement of the base conclusion for that context, not something a person concluded (`modules/LicenseManager/conclusions.ts:117, 291, 305`; `shared/types/licenses.ts:244-248`, develop `c780b643a8`). Live-verified 2026-12-07 on an org without the flag: `scoped` = `{ licenses, lastEditedBy, updatedAt, scope, isLegalAgent: false, hasOrganizationConclusion }`. So on a flagged org check `scoped.isLegalAgent` before reading a non-null `scoped.scope` as a person's conclusion (on a deployment older than CORE-7840 the field is missing and the two cannot be told apart from the read-back) — and `base` itself (hence the `scoped.scope: null` fallback) is the Legal Agent's own base row, not FOSSA's standard automated one: exactly one base row is read per revision, chosen by the flag, with no fallback between the two (`:143-146`, `:231-232`, `:251-256`). Flagged orgs also get an activity feed of what the Legal Agent concluded and what teammates edited — `GET /api/legal-agent/activity?limit=25` (cursor `before`; filters `projectLocators` **or** `releaseGroupIds` — lists of 1-100, as `projectLocators[0]=…` or a repeated / single plain `projectLocators=…`, never both — and `actor=agent|user`; CORE-7624, FOSSA `e247144c25`, tag 4.37.4, `routes/legalAgent/validators.ts:6-19`. The old singular `projectLocator` / `releaseGroupId` are no longer read and the schema is not strict, so sending them returns the **unfiltered** feed with HTTP 200) and `GET /api/legal-agent/activity/conclusions?rootRevisionLocator=…&hour=…` for the dependencies behind one entry (`docs/swagger/paths/legal_agent/*.yaml`, marked `x-internal`; requires premium + the flag — an org without it gets 403 `legalAgent is not enabled in this organization.`, live 2026-10-15 on 32098).
- **FOSSA writes the `base` row itself, during every dependency build, whether or not the organization has License Conclusions on** (`modules/BuildManager/index.ts:736` → `modules/BuildManager/parse.ts:268-320`, FOSSA develop `5a248a1963`, 2026-10-28): one declared license → that license; none declared and one discovered → that one; several → the LLM pass (the one branch the organization setting gates, `parse.ts:284`; it may decline and write nothing); the root project of a build never (`:194-198`). The row is `scope IS NULL AND is_legal_agent = false`, shared by every organization using that dependency revision. Conclusions are enabled when the deployment has them on (`llm:enabled` AND `llm:features:concludeLicenses:enabled`, `modules/FeatureManager/deploymentFeatures.ts:18-19`) AND the organization's License Conclusion setting is on (Settings → Organization → General → Features, `Organizations.licenseConcludedEnabled`; `modules/LicenseManager/conclusions.ts:648-664`); the old per-org `licenseConcluded` feature flag was retired by CORE-7634 (`1b181a0c0d`, 2026-09-17, first tag 4.34.109), so do not send anyone looking for it, and organizations on the Legal Agent flag take a separate conclusion path (`modules/BuildManager/index.ts:709-736`). The setting gates the read (`routes/dependenciesV2/index.ts:79-84` returns an empty `conclusions` object when off — the code comment at `routes/dependenciesV2/utils.ts:15` still calls this gate pre-GA and names CORE-5675, which was closed Won't Do on 2025-09-29; GA shipped under CORE-6390 (2026-10-13) and the organization toggle (CORE-6174) is the intended permanent control, so treat the read gate as current behaviour) and the asynchronous catch-up job for dependencies without a settled base row (`modules/BuildManager/index.ts:493-506`). Imported SBOM components get the same treatment, and the SBOM's own concluded field is never read as a conclusion; a dependency showing one declared license and "No licenses have been concluded" is in a catch-up state (triage order and receipts in `sbom-import.md`). CORE-7330 (FOSSA 4.34.89, 2026-08-27) fixed the class where an empty base row was recorded and never retried; such rows now retry on the next resolution (`conclusions.ts:345-349`).
- **There is no org-wide list endpoint** — `GET /api/license-conclusions` and `GET /api/v2/license-conclusions` both 404 (live-verified 2026-09-16). Auditing who concluded what across an org means the v2 dependencies list above (`exactLocators[]` → `.dependencies[0].conclusions`, on a revision that uses each dependency — not the `/correction/conclusions` route, which 404s on third-party locators), or the database (`"RevisionLicenseConclusions"`: `scope IS NULL` = automated; any other scope = a scoped row). Project corrections can ALSO write org-scope conclusion rows as a side-effect, **but only when the correction removes a license**: stamped `'system'` when removing a detected license is what first creates the correction (`ProjectCorrection.fromLocator` called with `skipLicenses`, `models/projectcorrection/model.ts:251-259`), or with the correcting user's email/username when `ProjectCorrectionManager` deletes a single corrected license and no other corrected license shares its license id (`if (!areOtherLicensesForThisSignature)`, `modules/ProjectCorrectionManager/index.ts:582, 609-623`). Corrections that only add or edit licenses write none (traced at FOSSA develop `5a248a1963`, re-pinned 2026-10-28 from `fe046cc9039a`; the `fromLocator` gate arrived in `0cf1253e36` — before it a newly created correction wrote the `'system'` row even when nothing was removed, so older rows can predate it). Either way, `last_edited_by` alone does not separate direct human conclusions from correction side-effects; cross-check `"ProjectCorrections"`.

## 3. Validate license IDs before writing

The server does **not** validate `licenseId` strings on these writes — a typo becomes bad data silently. Pre-check every ID (sub-second, read-only, no token needed) and compare the **returned** `licenseId` with the string you are about to write — the lookup is case-insensitive over license ids, names and scanner signatures and returns the canonical entry, so `/api/licenses/mit` and `/api/licenses/MIT%20License` both answer 200 with `"licenseId": "MIT"` (live 2026-12-10); a bare 200 does not prove your spelling is the id FOSSA stores:

```bash
curl -s "https://app.fossa.com/api/licenses/MIT" | jq -r '.licenseId // "INVALID"'   # must print exactly the id you will write; a 404 body prints INVALID
```

For a bulk plan, `POST /api/licenses` with `{"licenses": ["MIT", "Apache-2.0", …]}` returns the matching catalog entries — unknown strings are simply absent (`resolveLicenseSignature` per item, `modules/licenses/handlers.ts:16-19`), so diff the returned `licenseId`s against your list (`&onlyIds=true` on the query string trims each entry to `{licenseId}`; live 2026-12-10: `["MIT","Not-A-License-xyz","apache-2.0"]` → `MIT`, `Apache-2.0`). Both routes are in the published spec since FOSSA `a8193e414a` (2026-12-07; `docs/swagger/paths/licenses/getLicense.yaml`, `listLicenses.yaml`), and every full catalog entry now carries a `classification` — `permissive` | `weak-copyleft` | `strong-copyleft` | `restricted` | `unclassified` — derived from `copyleftType` and the restricted review `isRestricted` (restricted wins; `none` + a reviewed `isRestricted: false` = `permissive`; an unreviewed `none` stays `unclassified`, which is what `MIT` reads today while `GPL-3.0-only` reads `strong-copyleft`, live 2026-12-10). It is absent in the `onlyIds` / `idsAndMatches` list modes (`routes/licenses.ts:47-60`, `modules/licenses/handlers.ts:40`, `modules/licenses/utils.ts:90-93`, `shared/types/licenses.ts:22-26, 67-80`, `modules/licenses/README.md:122-146`, develop `e18a8e2369`) — useful when a correction or policy rule should depend on how restrictive a license is, but do not treat `unclassified` as "permissive".

FOSSA license IDs are mostly SPDX (`MIT`, `Apache-2.0`, `GPL-2.0-or-later`), plus some FOSSA-specific ones. When correcting a Linux-distro package, prefer the license stated in the distro's own copyright file (e.g. `changelogs.ubuntu.com/.../copyright`) over guessing from the upstream project.

## Bulk correction discipline

Applying corrections at scale (tens to thousands), follow the pattern that has survived production use:

1. **Plan file first** — build a JSON plan (`locator`, `projectLocator`, `licenseId`, `copyright`, `parentRevisionLocator`, source URL for the license determination) before any write. Keep the evidence.
2. **Test gate** — run ONE correction, read it back, confirm the shape, then run the rest.
3. **Checkpoint** — append each completed write to a checkpoint file so an interrupted run resumes without double-writing.
4. **Read back every write** — a 200 is not verification; the read-back matching your intent is.
5. **Verify the outcome, not just the writes** — if the goal was clearing issues, poll the issue count until it drops (allow for queue lag).
