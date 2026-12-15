# Fixing wrong or unresolved dependencies

A dependency shows as **unknown/unresolved** (no license, "FOSSA was unable to resolve…") when its locator doesn't match anything FOSSA can fetch — wrong ecosystem prefix (a Debian package typed as `mvn+`), missing Maven groupId, wrong architecture, or a genuinely internal package. There are four repair levers. Choose by root cause:

| Root cause                                                                          | Fix                                                |
| ----------------------------------------------------------------------------------- | -------------------------------------------------- |
| Locator is _right_ but resolution is stale/failed (data since backfilled, arch fix) | **Re-resolve** the same locator                    |
| Locator is _wrong_ (wrong ecosystem/name/groupId)                                   | **Two-step remap**: add corrected dep → ignore old |
| Wrong at the source (hand-written `fossa-deps.yaml`)                                | **Fix the file** and re-scan                       |
| Package is internal / genuinely unfetchable                                         | **User-defined dependency** (+ ignore old)         |
| Maven package lives only on a repository the org doesn't list (vendor SDK repo)     | **Add the repository** to the org (§5) + rescan    |

**Durability rule: if the bad locator came from a file (`fossa-deps.yaml`), fix the file too.** API-side repairs fix the live revision, but the next scan re-reads the file and resurrects the bad entries. File-vs-revision divergence is a real regression class — always converge both.

**No license is not the same as unknown.** A dependency can resolve and still carry no license: `status` reads `{resolved: true, unknown: false, unsupported: true}` and the license list is empty. FOSSA fetched and built the package, but the build recognized no source in it (`unsupported` is set when the build's source type is `unknown`, `modules/BuildManager/parse.ts:495` at FOSSA `4.39.0`), and the metadata declares no license. Typical case: a vendor SDK shipped as a binary AAR whose POM has no `<licenses>` block (live-verified 2026-12-09 on `4.39.0`: `com.aliyun.ams:alicloud-android-utdid` and `com.hihonor.mcs:push` went from unknown to this state once their repositories were added, §5). The row has left the unknown count, so there is nothing to re-resolve or remap. The license comes from the vendor's terms: record it with a license conclusion (`license-corrections.md`) or leave it to the user's review. Find unknown rows with `status.unknown`, never `status.unsupported` (a row at `resolved: false, unknown: false, analyzing: false` is a different case: unbuilt, handled by §1's rebuild); FOSSA marks `unsupported` deprecated because it gets misread as "unknown" (`shared/dependenciesV2/response.ts:13-16`).

All endpoints in this file are used by FOSSA's own web UI but are **not in the published API spec** (only the GET on the dependencies route is documented). They're stable in practice; treat them as informal.

In every path below, `{REV}` = your project **revision** locator, URL-encoded (e.g. `custom+1234/my-project$main` → `custom%2B1234%2Fmy-project%24main`), and `{DEP}` = the dependency locator, URL-encoded.

## 1. Re-resolve a dependency (same locator)

```
GET /api/revisions/{REV}/dependencies/{DEP}/resolve
```

Use when the locator is correct and FOSSA should now be able to resolve it (data backfill, transient failure). Failed resolutions are cached — a dep that failed once does not retry by itself; this endpoint forces it.

- **HTTP 200: the row leaves the unknown list, in one of two states.** Read `resolved` in the response body.
  - `"resolved": true`: FOSSA already had a built revision for that package version; it carries its license data at once. Done, unless the license list is empty (see "No license is not the same as unknown" above).
  - `"resolved": false`: the revision is new. The call created the record but **queued no analysis**, unlike §2's add, which queues a build itself (unless every earlier build of that locator failed and the retry cooldown has not expired). Line numbers at FOSSA `4.38.15`: route `routes/revisions/revisions.ts:971-1028` → `Revision.resolveDependencyLockDependency` (`models/revision/model.ts:1514-1553`) → `Revision.fromLocator`, which `findCreateFind`s the record (`:435-448`); nothing on that path queues a build. Same code at develop `861df76cc9` (route at `:1014`, method at `:1523`). Left alone, the row sits at `{resolved: false, analyzing: false, unknown: false, error: ""}` with no licenses indefinitely (the same state persisted for 3 days on revisions a scan created through the same `fromLocator` path). Ignore `parent_locator`: it is `orphan` on built and unbuilt rows alike.
  - For each `"resolved": false`, call `GET /api/revisions/{DEP}/rebuild`. Prefer this per-dependency call to the bulk `GET /api/revisions/{REV}/rebuild?action=dependencies` in `scanning.md`, which rebuilds every dependency of the project and needs project Edit. The per-dependency call is what the dependency drawer's "Reanalyze" button sends. `{DEP}` is the response's `locator`, URL-encoded, which can differ from the one you sent (e.g. a deb epoch `0:` is added); `/rebuild` looks up that exact locator.
  - Then poll the dependencies list (`GET /api/v2/revisions/{REV}/dependencies`, paginated, see §2 Step B) until the row's `status.analyzing` is `false` and either `status.resolved` is `true` or `status.error` is non-empty (a row still at `resolved: false` with no error either never got picked up or failed before the build wrote its error: `Revision.error` is only written for failures inside `buildSteps.run`, `faktory/jobs/builds/AutomatedBuild.ts:159-170`. Re-issue the rebuild **once**; if the row comes back in the same state, treat it as a permanent miss. `/rebuild` sets `rebuild: true`, which bypasses the 24 h per-locator failed-build cooldown (`modules/BuildManager/failedBuildCooldown.ts`), so never retry it in a loop), then read the outcome: `status.resolved` true with licenses = done; `status.error` non-empty = the build failed, treat it as a permanent miss (§4 or a license conclusion); `status.resolved` true with no licenses = built, but FOSSA has no license data for that package (see "No license is not the same as unknown" above). Observed: 30 Ubuntu deb rebuilds finished in under ~10 minutes (2026-12-03).
- **Error codes depend on the FOSSA build.** The route passes FOSSA's own typed errors through with their status and code, and wraps anything else as 500 `code: 1009` (`WriteFailedError`, message copied from the underlying error) (`routes/revisions/revisions.ts:1050-1057` at `4.39.0` `a3c7d16678`). Builds before `4.34.138` (`3c9905e347`) wrapped every failure as 500/1009.
  - **HTTP 404 `code: 1007` (`PackageNotFoundError`)**: FOSSA has no record of that package version and its fetcher could not find one (live-verified 2026-12-09 on `4.39.0`, Maven). That includes a package served by a repository you have just added to the org's Maven settings (§5): the route still returned 404/1007 with the repository configured, while a new scan resolved the same package (ANE-3498). The cause is not established; the org's Maven config does reach this path (`populateAuth`, `modules/fetchers/index.ts:567`), so treat it as observed behavior. Once a scan has fetched that version, the same call returns 200 at once, because `Revision.fromLocator` returns an existing record before it calls the fetcher (`models/revision/model.ts:398-410` at `4.39.0`). With no new scan coming, treat it as a permanent miss: §4, a license conclusion, or §5 if the package lives on a repository the org does not list.
  - **HTTP 500 `code: 1009`**: on builds before `4.34.138` this was how a missing deb/rpm/apk came back ("KnowledgeAPI was unable to resolve"): the package/version isn't in FOSSA's corpus (private packages, subscription-only distro repos, superseded point-versions dropped from the live index). Not re-probed since `4.34.138`: a current build may return a different status and code for it. Don't retry a permanent miss; route it to a user-defined dependency or a license conclusion.
- **Any other non-200**: the resolve step removes the unknown entry before it writes the resolved one, so a failure in between can leave the dependency in neither list. Re-read the dependencies list before retrying.

## 2. Two-step remap (wrong locator → corrected locator)

The API has a one-shot replace (`kind: "replace"` below), but it only works when the bad dependency lives in the resolved dependency graph. **Unresolved entries that originate from scan analysis or `fossa-deps.yaml` are outside that graph — replace 404s on them (`code: 2004`, "does not exist in the dependency graph").** The pattern that works everywhere, proven at scale:

**Step A — add the corrected dependency:**

```
POST /api/revisions/{REV}/dependencies
```

```json
{
  "dependencyData": {
    "kind": "new",
    "newDependency": {
      "kind": "locator",
      "fetcher": "mvn",
      "packageName": "org.apache.parquet:parquet-column",
      "revision": "1.13.1"
    }
  }
}
```

For a registry-qualified Maven locator (see `packages.md`), the registry URL goes at the front of `packageName`, ahead of `group:artifact`, e.g. `"packageName": "https://repository.cloudera.com/artifactory/cloudera-repos:org.apache.avro:avro-ipc"`; `revision` stays the bare version.

**Add the form that names the artifact the project resolves, not just a form with license data.** Maven coordinates are not unique across repositories: a vendor or internal build can reuse a public `group:artifact$version`, and the unqualified probe then returns the public artifact's licenses. Step B checks only licenses and `isUnknown`, so it would pass, and Step C would hide the real dependency behind the public one. When the listed locator carries a registry URL, add the form with that same registry URL. An unresolved Maven row is normally unqualified, because FOSSA adds the registry only after a successful fetch (`modules/fetchers/maven/index.ts:276-289` at FOSSA `4.39.0`), so an unqualified listed locator is not evidence that the project uses the public artifact. Add the unqualified form only after you confirm it: the version carries no vendor or build suffix, and the project's build pulls that coordinate from a public repository, not a private one. Otherwise, or if the added form does not resolve in Step B, do not fall back to another form for its license data: remove the added dependency and record it as a user-defined dependency (§4).

For deb/apk packages, distro coordinates go in **separate fields**, not in the name:

```json
{
  "dependencyData": {
    "kind": "new",
    "newDependency": {
      "kind": "locator",
      "fetcher": "deb",
      "packageName": "libacl1",
      "revision": "2.3.1-1",
      "distro": "ubuntu",
      "distroRelease": "22.04",
      "arch": "amd64"
    }
  }
}
```

**Step B — confirm it resolved.** Read the dependencies list (`GET /api/v2/revisions/{REV}/dependencies`, paginate — `count` is clamped to [25, **100**] per page, `count=1000` still returns 100; the body carries `total`, so loop `page` until you've collected `total` — see `reports.md`) and check the added locator has licenses and `isUnknown: false`. Not every plausible correction resolves — a wrong Maven groupId can 200 on add and still be the wrong package. Probe the registry first (see `packages.md`) to raise the hit rate.

**Step C — only if Step B passed, ignore the old locator:**

```
PUT /api/revisions/{REV}/dependencies/{OLD_DEP}/ignore
```

`{OLD_DEP}` is the locator exactly as the dependency list returns it, including a registry URL if it has one (`mvn+https://…:group:artifact$version`). Never send any form other than the one the dependency list returns, whichever form you probed or added in Step A: this route appends whatever locator you send without checking it against the revision (`routes/revisions/revisions.ts:1196-1226` at FOSSA `4.39.0`), so any other form ignores something else (possibly the corrected dependency you just added) and leaves the unknown row in place.

The unknown count drops; the corrected dep carries the license data.

The ignore is a locked write to the project's `transitive_excludes` (CORE-7769, FOSSA `d3fb75597e`; code at develop `b51a25a5a1`, `routes/revisions/revisions.ts:1128-1159`): a revision outside your org 404s `Revision for locator (…) was not found` (`:1133-1135`, CORE-7732), re-ignoring an already-ignored locator leaves the list unchanged (still 200 `[]`, still audit-logged as `IGNORE_DEPENDENCY` and recounted — `:1143-1155`), and while FOSSA's ignore-event ramp is on for the deployment (`kafkaEvents:ignoredDependencyEventsEnabled`, `modules/KafkaEvents/projects/ignoredDependencies.ts:28-29`) a locator that would grow the list past **5000 entries, or is longer than 512 UTF-8 bytes**, is refused with 400 `A project can ignore at most 5000 dependencies, and each locator can be at most 512 bytes.` (`routes/revisions/revisions.ts:398-410`, `shared/ignoredDependencies.ts:8-11, 22-30`). The same bound applies to a `transitive_excludes` list sent through `PUT /api/projects/{PROJECT}` (`routes/projects/utils.ts:41-51`) and is restated in the published spec (`docs/swagger/paths/projects/locator.yaml:470, 753`). Code-traced only — not live-probed (write path).

**Bulk ignore** (informal; CORE-8073, FOSSA `6bdc11884e`, 2026-11-30 — not in the published spec, and a deployment older than that does not have the route): `PUT /api/revisions/{REV}/dependencies/ignore` with body `{"locators": ["…", "…"]}` (at least one, exact locators) **or** `{"filters": { … }}` (the `/v2` dependency-list filters, at least one non-empty) — one or the other, and no other top-level key (`ignoreDependenciesRequestBodyValidator`, `shared/dependenciesV2/filterSchema.ts:96-114`; handler `routes/revisions/revisions.ts:1229-1320`, develop `c780b643a8`). Same guards as the single-locator route above (`:1190-1221`): own-org revision or 404, project Edit, the locked `transitive_excludes` write and its bound, one `IGNORE_DEPENDENCY` audit entry per locator. It differs in four ways: it acts only on dependencies the revision's dependency list returns for those locators/filters, so a locator that matches nothing is silently skipped (the single route appends whatever locator you send); a matched dependency that was **manually added** is removed from the revision (`REMOVE_DEPENDENCY`) rather than ignored; it queues an issue rescan of the revision; and it answers **204 with no body**, not 200 `[]`. **Prefer `locators`; treat `filters` as dangerous.** Only the outer object is strict: inside `filters` an unrecognised key is dropped without an error (`filterValidator` is built from plain `z.object` schemas, `filterSchema.ts:14-93`), and the non-empty check runs on what is left and counts any boolean as non-empty (`:101-110`). So a misspelt filter (`license` for `licenses`) silently widens the match to everything the remaining filters select, and that whole set is ignored — and its manually added members removed — behind a 204. The accepted keys are the `DependencyFilterKeys` values (`depth`, `licenses`, `title`, `status`, `fetchers`, `showIgnored`, …, `shared/dependenciesV2/request.ts:29-75`). Before sending `filters`, run the same filters through `GET /api/v2/revisions/{REV}/dependencies` and check that `total` and the rows are exactly the set you mean to ignore; afterwards read the list back to confirm what changed. Prefer the single-locator route for Step C until you have seen the bulk one take an unresolved locator. Code-traced only — not live-probed (write path).

**If Step B failed**, remove the added dep so you don't leave clutter, and re-derive:

```
DELETE /api/revisions/{REV}/dependencies/{ADDED_DEP}
```

One-shot replace, for deps that ARE in the resolved graph (e.g. correcting a resolved-but-wrong dep):

```json
{
  "dependencyData": {
    "kind": "replace",
    "newDependency": {
      "kind": "locator",
      "fetcher": "…",
      "packageName": "…",
      "revision": "…"
    },
    "overwrittenLocator": "mvn+wrong:thing$1.0"
  }
}
```

If it returns 404 `code: 2004`, fall back to the two-step.

Deriving corrected locators, common classes:

- Debian/Ubuntu typed as `mvn+`/`pip+` → `deb` with `distro`/`distroRelease`/`arch` fields
- Maven artifact missing its groupId (`mvn+widget$1.0`) → find the real coordinate on Maven Central, probe it against FOSSA's registry, then use `group:artifact` as `packageName`
- Go vanity imports → the canonical module path (`k8s.io/klog/v2`)
- Never guess-and-ignore: ignore the old locator **only after** the corrected one demonstrably resolves.

## 3. Fix the source file (`fossa-deps.yaml`)

If the bad locators originate in a hand-written `fossa-deps.yaml`, correct the `type:` / `name:` / `version:` entries in the repo and re-analyze. Schema notes that bite:

- The Python type is **`pypi`**, not `pip`.
- `type:` is a closed list parsed by `depTypeFromText` (`fossa-cli src/App/Fossa/ManualDeps.hs:713-737`); `conan` joined it on 2026-09-29 (`082d3a84`, first shipped in CLI **v3.20.0**; the server's matching `pkg:conan` SBOM purl converter landed 2026-09-28) — on any CLI before v3.20.0 an unknown type fails the YAML parse (`depTypeParser`, `:540-543`: `dep type: conan not supported`), so nothing from that file uploads. Check `fossa --version` before writing a type newer than the CLI in CI.
- Maven `name` is **`group:artifact`** (both parts).
- `deb` is a first-class referenced-dependency type: `type: deb` with `name`, `version`, `os` (lowercase, e.g. `ubuntu`), `osVersion`, `arch`.
- `git` names pass through **verbatim** into the locator (`git+<name>$<version>`): `name: github.com/curl/curl` → `git+github.com/curl/curl$<sha>`; `name: https://github.com/curl/curl` → `git+https://github.com/curl/curl$<sha>`. To reproduce an existing locator (e.g. replicating another org's dependency set), copy its exact host form — the CLI docs' "full link" wording is not a normalization (live-verified 2026-09-16: 56/56 locators byte-identical only after switching bare-host entries to bare-host names).
- **`git` dependencies and CVEs — write the GitHub owner and repository in lowercase.** Vulnerability matching on `git+` locators compares the `owner/repo` string case-sensitively against lowercase keys, so the canonical mixed-case spelling of a repository silently returns no CVEs. Live-verified 2026-09-21, same releases, both spellings resolving to the same commit: `github.com/Mbed-TLS/mbedtls` v2.28.0 → 0 vulnerability issues, `github.com/mbed-tls/mbedtls` → 9; `github.com/DMTF/libspdm` 2.3.1 → 0, `github.com/dmtf/libspdm` → 2. This affects every hand-written `git` name: `fossa-deps` entries, and locators added through `POST /api/revisions/{REV}/dependencies` (§2, `"kind": "locator"`), which stores `packageName` exactly as typed. `pkg:github/...` purls in an imported SBOM are the exception: they are lowercased on import (verified: `pkg:github/Mbed-TLS/mbedtls@v2.28.0` → `git+github.com/mbed-tls/mbedtls$…`). This pulls against the byte-identical replication advice in the previous bullet: when the source org's locator is mixed case, a faithful copy carries the missing CVEs with it, so lowercase it and accept the locator difference.
- `git` `version` takes a **tag or a commit SHA**; FOSSA resolves either to the commit (`git+github.com/openssl/openssl$<sha>`), and CVE matching follows git history, so an untagged commit between two releases gets the right list (verified with an untagged commit between `openssl-3.0.13` and `openssl-3.0.14`). Coverage is per upstream project, though — zero CVEs on a `git` dependency is not proof of a clean bill. Verified covered: openssl, zlib, mbedtls, libspdm, brotli, oniguruma, jansson. Verified NOT covered: BusyBox via its GitHub mirror, and repositories whose tags are dates (`tianocore/edk2` at `edk2-stable202311`), which never parse as versions. For those, import an SBOM component with a `cpe` instead (see `sbom-import.md`). CVE data for a revision FOSSA has never seen is computed after the first scan, so wait for the issue scan to report `SCANNED` and re-read before trusting a zero.
- apk/deb locator shape, when deriving entries from existing locators: `deb+<name>#<os>#<osVersion>$<arch>#<version>` — e.g. `deb+bash#debian#12$amd64#0:5.2.15-2+b9` (the epoch stays in `version`). rpm differs: `rpm-generic` takes a separate `epoch:` fossa-deps field that the CLI prepends as `<arch>#<epoch>:<version>` — don't copy an epoch into `version` for rpm (`fossa-cli src/App/Fossa/ManualDeps.hs:350-370`).
- **One malformed entry can silently zero the whole file** — a locator containing `: ` (colon-space) parses as a broken YAML mapping and the upload contains 0 dependencies with no error. After any edit, run `fossa analyze --output` (dry run) and confirm the dependency count before trusting a scan.

## 4. User-defined dependency (internal/unfetchable packages)

For packages FOSSA can never fetch (internal builds, custom kernels, private forks), create a user-defined dependency carrying the license data yourself, then ignore the unresolvable original:

```
POST /api/revisions/{REV}/dependencies
```

```json
{
  "dependencyData": {
    "kind": "new",
    "newDependency": {
      "kind": "user",
      "name": "acme-internal-crypto",
      "version": "3.1.4",
      "licenses": [
        {
          "licenseId": "GPL-2.0-only",
          "text": "…full license text…",
          "copyright": "Copyright (c) Acme",
          "url": "https://…/COPYING",
          "title": "GPL-2.0-only"
        }
      ]
    }
  }
}
```

- User-defined dependencies are **org-scoped and de-duplicated** — creating the "same" one in two projects reuses one record.
- `licenseId` is **not validated server-side** — pre-check every id against `GET /api/licenses/{id}` and compare the returned `licenseId` with the string you will write (the lookup is case-insensitive over ids, names and scanner signatures and returns the canonical entry, so `mit` answers 200 with `"licenseId": "MIT"`; recipe and bulk form in `license-corrections.md` → "Validate license IDs") or you'll store a typo as data.
- For an internal _rebuild_ of an open-source package (e.g. a patched BSD tool), the honest license is the upstream one; put provenance in the license `url`.

## 5. Add a Maven repository to the organization (vendor-only packages)

Use when a Maven dependency is unknown with an empty `status.error`, and the package lives only on a vendor's own repository (common for Android vendor SDKs). Confirm it first: the artifact's `maven-metadata.xml` and its POM answer 200 on the vendor repository and 404 on the repositories the org already lists.

```
GET /api/organizations/{ORG}/settings/languages/mvn
PUT /api/organizations/{ORG}/settings/languages/mvn
```

`{ORG}` is the numeric org id, the number in your `custom+{ORG}/…` project locators. `{ORG}` must be the token's active organization (403 otherwise, `routes/organizations/middlewares.ts:13-23`), and the token's user needs the org's language-settings View (GET) and Edit (PUT) permissions (`modules/OrganizationSettingsManager/languages/LanguageSettingsManager.ts:101-135`). The body is `{"repositories": [{"_id", "id", "url"}], "servers": [{"_id", "id", "username", "password", "hasPassword"}]}`, every key optional (`mvnConfigValidator`, `modules/fetchers/validators.ts:75-94`; route `routes/organizations/organizationSettings.ts:942-955`, which answers 204 with no body). Line numbers at FOSSA `4.39.0` `a3c7d16678`, unchanged at develop `a745f6834d`.

- **The PUT replaces the org's whole Maven config.** It stores your body as the new `mvn` entry (`LanguageSettingsManager.ts:142-163`), so a repository you leave out is deleted, and so is `servers` if you omit it. Always GET, append, and send the whole object back. Server passwords survive because GET returns each server with `hasPassword: true` and no password (`omitFetcherConfigSecrets`, `modules/fetchers/fetcherUtils.ts:540-560`), and the PUT copies the stored password back into any server sent with its original `_id` and `hasPassword: true` (`mergeFetcherConfigSecrets`, `:566-602`; Maven `hasSecret`, `:386-388`). An entry without `_id` gets a new UUID (`addFetcherConfigIDs`, `:135`), and that happens before the password merge (`LanguageSettingsManager.ts:145-154`). So **if any `servers` entry in your GET has no `_id`, do not PUT**: that server would be stored with a new `_id` and no password, losing its credentials. (Entries can lack an `_id`: the public repositories seeded into new orgs, for one, are written without one.)
- **The listed repositories are the whole search list.** With at least one org repository, FOSSA's Maven fetcher tries only those; an empty list falls back to FOSSA's built-in default servers (`modules/fetchers/maven/utils/servers.ts:18-36`). Exception: a locator that carries its own registry URL (`mvn+https://host/path:group:artifact$version`) is fetched from that one server, and the org list is ignored apart from lending credentials to an entry whose URL matches (`:49-78`); adding a repository does not change that. Traced on FOSSA's local Maven fetcher; Sparkle, which runs first (`modules/fetchers/sparkle_fallback.ts:219-243`), receives the whole repository list and its handling of a URL-qualified locator is not traced — so check the locator form before using this lever, and if the rescan still leaves it unknown, that is the likely reason. New orgs are seeded with Central, Google and other public repositories (`models/organization/index.ts:464-473`). If your GET returns `null` or no `repositories`, the recipe below stops: build the list by hand with Maven Central (`https://repo1.maven.org/maven2`) and anything else you still need alongside the new entry, and copy the GET's `servers` array back unchanged (every `_id` and `hasPassword` intact) so the stored passwords survive. If the GET returned `null`, roll back with a PUT of `{"repositories": []}`: the validator rejects `null`, and an empty list restores the fallback. If `repositories` or `servers` comes back as an object (a legacy map keyed by index) instead of an array, the recipe also stops: convert it to an array by hand, keeping every `_id`, and never send it through the append.
- **It is org-wide**: every project's next Maven scan in the org searches the new repository. Say so before you write (ground rule 6).
- **Concurrent changes are lost.** The route has no version check (`organizationSettings.ts:942-955`), and the read-back compares only with your own snapshot, so a repository or server another admin adds between your GET and your PUT is removed without an error. Keep that window short. Before a delayed rollback, GET again and diff it against `mvn-before.json`: PUTting the old snapshot hours later replays a stale config.

```bash
set -euo pipefail                                                                   # any failed step stops the recipe before the PUT
ORG=1234
URL="https://app.fossa.com/api/organizations/$ORG/settings/languages/mvn"
# mvn-before.json is the rollback. Never overwrite it: a rerun after a PUT would snapshot the changed config
[ ! -e mvn-before.json ] || { echo "stop: mvn-before.json exists from an earlier run, which may or may not have reached the PUT; see Rollback below"; exit 1; }
curl -sf -H "Authorization: Bearer $FOSSA_API_KEY" -o mvn-before.json.tmp "$URL"   # a failed GET leaves no snapshot
mv mvn-before.json.tmp mvn-before.json
# stop on a null/empty config (you would drop the built-in fallback), on a legacy object-map
# instead of arrays (the append would fail), or on a server without _id (it would lose its password)
jq -e '(.repositories | type == "array") and (.repositories | length > 0)
       and ((.servers // []) | type == "array") and all((.servers // [])[]; ._id)' mvn-before.json >/dev/null \
  || { echo "stop: empty, legacy-shaped, or server without _id; see the bullets above"; exit 1; }
jq '.repositories += [{"id": "vendor-releases", "url": "https://repo.example.com/releases/"}]' mvn-before.json > mvn-put.json
# never PUT an empty or malformed body: an empty body is accepted as {} and deletes the whole config
test -s mvn-put.json && jq -e '(.repositories | type == "array") and (.repositories | length > 1)' mvn-put.json >/dev/null \
  || { echo "stop: computed PUT body is empty or malformed"; exit 1; }
curl -sf -o /dev/null -w '%{http_code}\n' -X PUT -H "Authorization: Bearer $FOSSA_API_KEY" \
  -H 'Content-Type: application/json' --data @mvn-put.json "$URL"                  # expect 204
curl -sf -H "Authorization: Bearer $FOSSA_API_KEY" "$URL" > mvn-after.json
# every original entry must survive; this prints nothing when they do. Compare id/url only:
# the PUT gives an original that had no _id a new one
comm -23 <(jq -r '.repositories[] | [.id, .url] | @tsv' mvn-before.json | sort) \
         <(jq -r '.repositories[] | [.id, .url] | @tsv' mvn-after.json | sort)
jq '.repositories[] | select(.id == "vendor-releases")' mvn-after.json             # has an _id now
```

Rollback: PUT `mvn-before.json`, but only if it passes the same `jq -e` shape check as above (never PUT an empty file: an empty body is accepted as `{}` and deletes the whole config). The recipe refuses to start while that file exists, so a rerun cannot replace the original snapshot with an already-changed config. If a run stops, do not rerun it: it may have stopped before the PUT, so GET the config and compare it with `mvn-before.json` before deciding to finish by hand, roll back, or move the snapshot aside and start again. Move `mvn-before.json` aside only once the org config is where you want it. Live-verified 2026-12-09 on `4.39.0`: 204, the originals read back identical by `_id`, id and URL, and the added entries carried new `_id`s; a later PUT of the shorter original list removed the added entries.

**It takes effect on the next scan only.** The existing revision keeps its unknowns, and §1's resolve returns 404 `code: 1007` for a package FOSSA has never fetched, even with the repository configured (ANE-3498, live-verified on `4.39.0`). Ask the user to rescan (a new `fossa analyze` or import). After the rescan, re-read the dependency list: vendor SDKs shipped as binary AARs often resolve with no license (see "No license is not the same as unknown" above).

**Repositories without `maven-metadata.xml` don't work this way.** The Maven fetcher reads the artifact's `maven-metadata.xml` before its POM (`mvnView`, `modules/fetchers/maven/index.ts:227-243`), so a repository that serves POMs but no metadata file cannot resolve the package. Example: Flutter engine artifacts on `https://storage.googleapis.com/download.flutter.io` (ANE-3442). Live-verified 2026-12-09: with that repository in the org settings, a new scan still left `io.flutter:flutter_embedding_release` unknown. Use §2, §4 or a license conclusion for those.

## Bulk-run discipline

Same as corrections (see `license-corrections.md`): plan file with evidence → single-item test gate → append-only checkpoint (resume without double-writes) → read back every write → verify the outcome metric (unknown count, issue count) with queue-lag tolerance, not just HTTP 200s.
