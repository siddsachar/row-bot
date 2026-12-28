# Integration discovery contracts

Reviewed 3 October 2026. Catalog metadata is untrusted input. A listing, supported
format, authenticated connection and successful approved tool use are separate
facts. Nothing here establishes live-account compatibility.

## Source eligibility

| Source | Contract and current discovery policy |
| --- | --- |
| Vendor recommendations | Local metadata: 218 recipes (190 hosted endpoints, 28 local commands), each with its own review date. 50 are written by hand in `recommended_servers.json`; 168 are written from a vendor's reviewed way in `apps.json`. 27 hosted endpoints' URL and sign-in method were checked against vendor documentation on 4 October 2026, live accounts untested. Eight (GitHub's two hosted ways, Notion, Linear, Sentry, Supabase, Stripe, Context7) were validated live with Row-Bot on Windows on 5 to 8 October 2026 and are marked `tested_with_row_bot`. Sign-in is declared only where any client can sign in or an API key header is documented. Developer fixtures are explicit `examples` or imports, never normal recommendations. |
| Featured skills | Local `skills.json`: 40 skills referenced at pinned commits in 17 official and maintainer repositories, each under an OSI licence checked at that commit (proprietary, unlicensed and share-alike skills were left out). Opens Skills Discover; adding one reads the pinned folder from GitHub after consent. |
| Official MCP Registry | A full local mirror of every latest v0.1 record, shipped as a compressed snapshot and indexed on this computer. Search sends no request. Only an explicit **Update** or **Update all** in Apps › Advanced › Catalogs (or **Update catalogs automatically**, off by default) reads the Registry, as `updated_since` deltas. Preview and new configuration publication recheck the exact name/version and recipe against current status. |
| ClawHub skills | Documented public v1 search/list/detail/download. Complete pinned bundles and publisher identity remain owned by Skills Hub. Installation rechecks current moderation and the exact version. Summaries are shown as plain text; downloads, stars and the official flag pass through as publisher signals. |
| GitHub skills | Existing bounded maintainer repository roots through the GitHub owner and documented repository contents/tree APIs. Explicit imports preserve subdirectories/revisions. No arbitrary repository search or upstream install CLI. |
| Hermes packages / MCP recipes | Existing pinned catalog and recipe adapters. Ordinary sources, not format authorities. Fresh package inspection/publication rejects unavailable, removed or changed catalog identities. The exact reviewed catalog migration redirect remains the only exception. |
| Row-Bot native marketplace | Saved marketplace metadata only. Its existing reviewed refresh and install lifecycle remain canonical. |
| Built in | Row-Bot's own accounts (Google, GitHub, X), channels and key-based tools, read from their owners; no service is contacted and no program is started. Each opens its owner's page. |
| Windows connectors | Only on Windows builds whose On-device Agent Registry (`odr.exe` in the Windows system folder) is present; hidden elsewhere. `odr.exe list` runs only on an explicit update of this catalog, and searching reads the saved list. Row-Bot never adds, removes or configures a connector. |
| Composio | A third-party hosted broker, `explicit_only` until the person turns it on in Apps › Advanced › Catalogs after its disclosure (a separate Composio account; requests and results for those apps pass through it). Its catalog cannot be listed without an account, so Row-Bot searches its own list of app names (`broker_apps.json`). Its remote code tools start off and its acting tools ask every time. |
| skills.sh | Discovery unavailable: documented v1 requires Vercel OIDC. Anonymous legacy responses do not establish a desktop contract. Existing imports and installed provenance remain available. |
| Glama | Discovery unavailable: directory reads require an API key; the data license requires visible Glama credit on each displaying view and a backlink for every listing. Access/license integration is not implemented. No telemetry endpoint is used. |
| PulseMCP | Discovery unavailable: B2B tenant/key access has no approved desktop integration. |
| Smithery | Discovery unavailable: documented bearer authentication conflicts with the observed anonymous response; desktop access remains unresolved. |
| browse.sh / LobeHub | Discovery unavailable pending an established skill catalog contract. Existing explicit imports remain available. LobeHub agent-prompt conversion is not evidence of Agent Skills compatibility. |
| ClawHub plugin packages | Discovery deferred after a bounded documentation assessment. `bundle-plugin` includes multiple formats; only actual Agent Plugins 1.0 declarative skills/MCP contents can use the existing portable owner. Native OpenClaw SDKs, hooks, settings and client-specific bundle mappings are not implemented. |

Primary contracts: [Registry aggregation](https://modelcontextprotocol.io/registry/registry-aggregators),
[Registry metadata terms](https://modelcontextprotocol.io/registry/terms-of-service),
[ClawHub API](https://docs.openclaw.ai/clawhub/http-api),
[OpenClaw bundle formats](https://docs.openclaw.ai/plugins/bundles),
[GitHub contents API](https://docs.github.com/en/rest/repos/contents),
[Hermes catalog](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/features/plugin-catalog.md),
[skills.sh API](https://www.skills.sh/docs/api), [Glama API](https://glama.ai/mcp/reference),
[PulseMCP API](https://www.pulsemcp.com/api/docs/v0.1),
[Smithery API](https://smithery.ai/docs/api-reference/servers/list-all-servers),
[Notion setup](https://developers.notion.com/guides/mcp/get-started-with-mcp),
[Linear setup](https://linear.app/docs/mcp).

The prior read-only probes observed Registry, ClawHub and anonymous Smithery
responses, and a 401 from documented skills.sh v1. They did not authorize accounts,
execute packages or validate service tools. Optional provider credentials are not
supported by this implementation; no shared desktop secret is shipped.

## Registry mirror: snapshot, index and updates

`registry_snapshot.jsonl.xz` is packaged with the application: the latest
Registry records (98,794 of the 104,616 captured on 24 December 2026; see "What is
left out"), normalized and sorted by name, as xz-compressed JSON lines. A header records the source, capture time, the newest
`updatedAt` (the update watermark), the record count and the SHA-256 of the
records; the loader refuses a changed digest, schema or oversized file. The same
records and capture time always produce the same bytes.

The snapshot is a developer build step. It reads the public Registry read-only,
one page at a time with a pause between pages and backoff on throttling, and falls
back to a saved capture when the network is unavailable:

```powershell
uv run python scripts/build_mcp_registry_snapshot.py --sync
uv run python scripts/build_mcp_registry_snapshot.py --sync --since src/row_bot/mcp_client/registry_snapshot.jsonl.xz
uv run python scripts/build_mcp_registry_snapshot.py --input registry.json --captured-at 2026-10-02T07:47:45Z
```

`registry_signals.json.xz`, beside it, holds the quality signals ranking uses: per
GitHub repository the snapshot names, its stars, last push, archived flag, fork
parent and licence; per Registry record, its first publish time and version count.
Release preparation writes it with `scripts/build_catalog_signals.py` (the manual
**Catalog signals** workflow runs it with the workflow's own read-only
`GITHUB_TOKEN`). It is JSON lines too. At start-up Row-Bot copies it, once per
release, into a small SQLite file under `catalogs/` and looks names up there, so
it never holds them all in memory; without it, search ranks without stars. A
user's catalog update refreshes Registry records, not signals.

At start-up Row-Bot builds a local SQLite FTS5 index under `catalogs/` in the data
folder when it is missing, a release ships a newer snapshot or other signals. Searching only reads
that index; it never builds, writes or contacts the Registry. Records pass from
the snapshot, or from the old index and an update's changes, into the new index
one at a time, so building it takes no more memory as the Registry grows. A
snapshot's digest is only known after its last record, so the new index replaces
the old one only after the whole snapshot was checked.

The index's number (`index.SCHEMA`) and its file names say who can read it. 5.5 has its own index
(`registry.json`, number 4) and can't read the records 5.6 writes, so 5.6 keeps its index beside it
(`mirror-5.json`) and leaves 5.5's as it is: going back to 5.5 finds it. An app list the person updated in 5.5
is taken over when it is the newer one. When the stored shape changes, so does the number
(`tests/subsystem/integrations/test_catalog_index_versions.py`).

What the Registry may cost a person's computer has a budget, checked with the
directory (`scripts/catalog_pack.py measure`): megabytes in the installer, index
size on disk, processor time and peak memory, measured by building the index as at a
first start, and the number of servers. The checks warn from 80% of a budget on,
and signing refuses a catalog over one. SVG icons are dropped at normalization.
Registry metadata is CC0; that does not license packages or imply endorsement.

### What is left out

Two kinds of record are left out of Row-Bot's copy (`integrations/registry_rules.py`):

- A record Row-Bot can't set up: it is deprecated, names no address or package,
  or needs something Row-Bot can't express (more than 16 declared remotes, for
  example).
- A record whose publisher already lists one that connects exactly alike: the
  same transport and address or package, the same headers and variables, and the
  same questions (their name, where the answer goes, whether it is required or
  secret, its default and choices). Only versions and the wording of a question
  may differ, and the wording counts too when the answer is part of the address
  or the command. The first one published stays, and is also found by the others'
  titles. Their descriptions are not searched. Someone who connected one that is
  left out finds that connection when they open the one that stayed.

A record the app directory refers to, or one by the vendor of an app in it,
always stays, listed with the reason when it can't be set up. Nothing is left out
for being unpopular. `scripts/trim_catalog.py` applies this to a release's
snapshot and signals, and a person's own Registry update applies it to what
changed, so a record left out doesn't come back with an update. A server left out
can still be added from its link, if Row-Bot can run it. If a publisher later
removes the record that stayed, the others are back with the next release.

## The signed catalog pack

**Signing isn't in use yet.** The app ships no catalog key (`PUBLIC_KEYS` in
`integrations/pack.py` is empty), so releases ship the catalog with the
`{"development": true}` marker, as part of the app. The release checks that it
loads, belongs together and is recent. What follows applies once a key is added,
which is to be decided before Row-Bot fetches catalogs between releases.

A release ships its catalog files as one pack: `apps.json`,
`recommended_servers.json`, `broker_apps.json`, `icons.json`, `skills.json`,
the Registry snapshot and its signals. `integrations/catalog_pack.json` names
the pack's version, the Row-Bot version it was made for, and each file's size,
schema and SHA-256, with an Ed25519 signature over all of it
(`integrations/pack.py`). Each process checks the signature and every file once,
before it reads any of them, and never contacts a network to do it.

- A good pack is copied to `catalogs/pack/` in the data folder at start-up.
- A shipped pack that is unsigned, changed, incomplete, made for another version
  of Row-Bot or signed by another key is refused whole. The kept copy is used if
  it still verifies. With none, the catalogs are empty, the Apps and Skills pages
  say the catalog couldn't be checked, and connected apps and their access are
  untouched.
- Between releases the file is `{"development": true}`: catalog files change
  freely, and the release gate then refuses that build. The marker counts only in the
  application folder, never in the data folder.
- The signature covers what Row-Bot ships. Records from an explicit Registry
  update aren't signed; they are read from the Registry and labelled by the
  same rules as before.

The key is made and used only on the owner's signing machine; see
[Sign the app catalog](RELEASING.md#sign-the-app-catalog).

## Catalog review

The app directory says who is Official, where a sign-in goes and what each
permission is called, so every change to it is reviewed against the vendor's own
documentation.

**The weekly report.** `.github/workflows/catalog-health.yml` runs
`scripts/catalog_health.py` every Monday with a token that can only read, and
puts its report in the run's summary, worst first. The report, its findings as
JSON and a patch are also in the run's `catalog-health` artifact. For each hosted
address it sends one unauthenticated `initialize` and reads the sign-in metadata
the server publishes; it asks npm, PyPI and GitHub about packages and
repositories, and the Registry for its changes. An address that doesn't answer,
answers 404, 405 or 410, or publishes nothing about signing in is asked once more, half a
minute later, before the answer counts. An address with a part the person fills
in can't be asked: the report lists it to check by hand. Whether a sign-in could start
is judged by the rules Row-Bot's own sign-in follows. An address Row-Bot only recognises
that answers without a sign-in is told once, since nobody is offered one there. It never signs in, calls
a tool or installs anything, and it changes nothing: ending a way, with a
successor or a note, is a person's edit.

The run is red only when something needs a person soon: an Official way whose
address (one people are sent to, not one Row-Bot only recognises) or package is
gone, moved, deprecated or archived, or that Row-Bot can't sign in to (said every
week, whatever was accepted, until the directory or Row-Bot changes); a
review past its age gate; or the check itself could not see: most addresses in
one run, or the Registry or GitHub two weeks running. A server that times out or
turns the check away is "could not be checked", never gone. It counts once two
weekly runs in a row missed it, and one that only refuses the runner (403, 429)
never turns the run red. Small changes stay green.

**Settling a report.** Someone reads it. Then one command puts its patch, staged,
on a new branch from `origin/main`:

```powershell
uv run python scripts/apply_catalog_drift.py <run id>
```

The patch is made from what strangers publish, so the command refuses one that
touches anything but `scripts/catalog_health_baseline.json`, the record of what
the last accepted run saw, or that leaves it malformed. It commits, pushes and
opens nothing. Accepting the patch means the same change isn't reported again; it
never edits the directory. A changed address, sign-in server, permission or lead
way needs an edit to the directory with a source, on the same branch. The
orchestrator merges the pull request after a person has checked the report.

**Before merging a change to the directory:**

- [ ] The source is the vendor's own page or repository, and its link is in
      `facts.sources`. A Registry record, a listing site or the report itself is
      not a source.
- [ ] Text from the report was treated as data. Nothing in it was followed as an
      instruction.
- [ ] The address is under a domain the vendor controls, or the vendor's page
      names it exactly. Shared hosting never makes something Official.
- [ ] The sign-in server is the vendor's, and `client` says how Row-Bot signs in
      today (CIMD, registration, or the person's own app).
- [ ] Each permission's label says what it lets the server do. `reads` is set
      only when it can't change anything; `spends` when it uses credits.
- [ ] The lead way is active or beta, and is what someone asking for the app
      wants (not an admin tool).
- [ ] A deprecated or archived way names its `successor`, or a note says why
      there is none.
- [ ] `reviewed` is the day this was checked. `tested_with_row_bot` is set only
      after its live check passed.
- [ ] `uv run python scripts/catalog_review.py` passes: no featured app's review
      is more than 120 days older than the newest one (any app past 240 days is
      a warning). Release preparation and the weekly report measure against
      today instead.

## Updating catalogs and measuring coverage

`POST /api/v1/integrations/sources/{id}/update` starts one background update of a
source that declares `network: explicit` (the Registry, Hermes packages and MCP
recipes, ClawHub and GitHub skills, and Windows connectors where present);
`GET /api/v1/integrations/sources` reports its state. The Registry update pages
`updated_since` deltas from the mirror's watermark (with `If-None-Match` when an
ETag was saved; a full resync when the mirror is over
180 days old), builds a new index generation and swaps it in; any failure keeps the
previous index. It also caches up to 200 new Registry icons per update, only from each
publisher's own domain (its namespace's domain, or GitHub's content hosts for
`io.github` namespaces), with a generic User-Agent; PNG, JPEG and GIF are decoded and
re-encoded, and a failed icon is not asked for again for 30 days. An optional schedule
(`GET`/`PUT /api/v1/integrations/catalog-schedule`, daily, weekly or monthly, for all or
chosen catalogs) is off by default; only while it is on does a scheduler job run the
same updates.

Skill listings that share a content hash, an upstream folder or the opening of a long
declared description are one skill: the official, then most used, copy leads and
every copy stays an attribution.

`scripts/integration_coverage.py` reports, per catalog entry, whether its install plan
is complete or the exact reason it is not, offline and in a throwaway data folder.

## Network, proxies and their limit

Every catalog request goes through one fetcher (`integrations/safe.py`): https on
port 443 only, no automatic redirects (each hop is checked again), credentials
never sent to another host, identity encoding, and size and time caps. A direct
connection that cannot reach one checked address moves on to the host's next
checked address within the same deadline.

- **Reviewed catalog hosts** (the Registry, Hermes, ClawHub and the GitHub API and
  download hosts) use the system or environment proxy when one is set
  (`HTTPS_PROXY`/`NO_PROXY`, the Windows Internet settings or macOS network
  settings; only `http`/`https` proxies; PAC scripts are not run). Without a proxy
  they connect directly, only to an address checked to be public.
- **Any other host** (Registry icons fetched during an update, Registry bundles
  after consent, skill or plugin imports from a link, well-known skill indexes) is
  never sent through a proxy. It connects directly, only to a checked public
  address, so these fail on networks that allow traffic only through a proxy.
- **Limitation:** through a proxy, Row-Bot cannot see or check the address the
  proxy connects to; the host allow-list is then the protection. Proxy credentials
  go only to the proxy; TLS stays end to end with the reviewed host.

## Search API handoff

`POST /api/v1/integrations/items/search` accepts `kind`, `query`, optional
`sources`, `refresh`, `include_incompatible`, `cursor`,
`limit` (1-96, default 50) and the filters `labels` (any of `official`,
`reviewed`, `built_in`, `community`), `runs` (`anywhere`, `hosted`, `local`) and
`no_sign_in`. `GET /api/v1/integrations/items` takes the same filters as query
parameters (`labels` comma-separated). Filters apply before the Registry index
keeps its top 200 and before ranking, so counts stay true. Omit sources for the selected type's eligible catalogs;
source ids come from `GET /api/v1/integrations/sources`, and the server rejects
unknown ids.
`refresh=false` is passive/cache-only, including pasted query drafts. An explicit
Search uses `refresh=true`; Registry metadata still searches locally. Source
settings can request the named unavailable sources to inspect their typed
eligibility/reasons. Optional catalog credentials have no editor. The server
eligibility policy decides which sources can execute.

A four-slot coordinator applies eight-second source deadlines. It returns useful
partial outcomes, checks cancellation/disconnect, suppresses late search results
and propagates cancellation before source cache publication. In-flight blocking
transport reads can finish within their transport timeout; they cannot publish a
cancelled search revision. No forced process termination is involved.

A query word must start a word (the Registry's FTS prefix match, and the same in
every other source), so "reddit" never matches "subreddit". Each result gets a
`match`: `exact` (the query is its name or app name), `name` (every word starts a
word of its name, server name, app name, synonyms or jobs) or `description`. Each
gets a `label` by rule: `official` (the vendor badge below), `reviewed` (setup
recipes, featured skills, examples, or `tested_with_row_bot`), `built_in` or
`community`; an app card takes the best label of its ways.

Ranking is deterministic, one key for every source (`sources.order`, mirrored in
the Registry index's SQL): name matches before description-only ones; a community
record never wins on its name alone; an exact name; the label (official and built
in, then reviewed); featured order; quality; setup (hosted, a key, runs here, no
recipe); source popularity; then source precedence and stable ties. Quality is
`3·log10(1 + stars)` plus activity (2 within 90 days of the last push, or of the
listing's update without a repository; 1 within a year; −2 archived), plus 1 each
for a 12-word description, a licence, an icon and a known sign-in, less 3 for a
fork whose parent is listed and 2 for an unstarred first version under 30 days old.
`IntegrationEntryPage.best_match_id` names the first result when it is a name match
and official, reviewed or built in, or of quality 6 or more; `label_counts` counts
every result by label. The golden queries in
`tests/subsystem/integrations/test_search_ranking.py` pin what each must show. The
empty query lists featured app records only, never an alphabetical dump; the
Registry returns its top 200 matches and reports `truncated` beyond that. There is
no LLM and no popularity-as-safety score. The vendor badge comes only from rules: a
Registry namespace that is a vendor domain reversed or `io.github.<vendor org>`, or,
for reviewed recipes and the user's own configurations, a vendor endpoint host. A
Registry record attaches to an app and earns the badge through its namespace alone,
because any publisher can point a record at a vendor's endpoint.
Pagination uses the retained merged result, not another public search. Cursors
bind owner, query, type, source set and incompatible filter for 20 minutes;
expired cursors require a new search. Source adapters retain their bounded fetch
limits, so results do not claim exhaustive upstream coverage.

`IntegrationEntry` adds `attributions`, `evidence`
(`listed` or `inspected`), `tested_with_row_bot` and `auth_requirement`. Unknown
auth stays unknown. Uninspected rows stay `not_inspected`/`discover`, never ready.
Known incompatible rows appear only when searched for (or requested), with their
reason. One deployment (transport and endpoint with any fixed header or query
values, package and version, or the Registry record when there is no recipe) or
one pinned repository/subpath merges into the record of the most reviewed source.
So does one server listed several times: the same npm, PyPI or OCI package run the
same way at any version; the same repository under the same name, run the same way
(a repository alone never merges: most shared repositories hold different
servers); near-identical listings (one owner, the same name, run the same way,
descriptions sharing 90% of their words, the freshest leading); and a fork, folded
into its parent (counted in `forks`) unless the fork has more stars. Merged rows
keep every source's attribution.
`IntegrationSourceStatus` adds typed eligibility/access, enablement, snapshot
version/digest, fetched time and truncation. Installed inventory remains local.
Existing preview references remain owner-bound; setup, secrets, approvals,
profiles, idempotency and durability stay behind existing owners.

Settings › Apps and Settings › Skills read local results as the person types
(`GET /api/v1/integrations/items`). **Refresh catalogs** gets the app and plugin
lists again and sends no words of the search; for skills, **Search online
catalogs** does send them. Item pages show full-width detail and run setup as server plans.
Client AbortSignals and generation/identity checks suppress late search and
inspection output after navigation. Apps › Advanced › Catalogs shows provenance,
age, update state, opt-in brokers and exact unavailable-source reasons. Setup and
lifecycle controls delegate to the original owners; see
[implementation guidance](INTEGRATIONS.md) for authority and recovery.


## Registry declaration binding

The snapshot (schema 4, whose recipes carry their declared inputs) binds the
complete bounded delivery declarations to a SHA-256 setup digest, including remote
headers/variables, authentication extensions, package environment,
runtime/arguments, registry location and integrity fields. Header/environment
values and defaults are not copied into metadata, notes or a configuration; they
become declared inputs (`integrations/inputs.py`). Recipes come from HTTPS
streamable-HTTP or SSE remotes, from npm, PyPI and OCI packages on their default
registries (an image needs a fixed tag or digest and gets no folders, ports or
host network), and from MCP bundles named by their SHA-256. A secret on a command
line, a payment header, a custom registry, a package that runs as a web server and
unknown setup fields stay unsupported, with the reason shown; adding them is a
separate owner change.
An alternate supported recipe may still be selected, with the entire declared
variant set bound to its review. This is conservative: changes to unused variants
can also require review again.

Search identity includes the setup digest. Preview and configuration publication
recompute it from current exact-version metadata; any setup change invalidates
the earlier review. A snapshot of any other schema is refused, so an older saved
copy cannot authorize an import.
The bound input is at most 64 KiB with at most 16 remotes and 16 packages; oversized
declarations are rejected rather than truncated into a misleading identity.
Browser abort/stale-response handling is implemented.
Setup preserves unknown authentication and derives readiness from saved owners.
A recipe indicates representable declarations only: authentication, prepared
package dependencies and successful tool use need independent evidence.


## Evidence and remaining validation

Primary access contracts above were re-read on 3 October 2026. The six earlier
unauthenticated probes on that date remain point-in-time evidence: skills.sh v1
returned 401, while its legacy path and Smithery returned 200. Those responses do
not resolve documented authentication, licensing or desktop access requirements.
No accounts, provider credentials, runtime downloads/execution or service writes
were authorized by this metadata review. There is no guessed endpoint or HTML
fallback for unavailable catalogs.

The UX5 assessment records at least 20 publisher-distinct real candidates using
preserved dated public envelopes, exact versions, hashes and current parser
outcomes. Listing, metadata/package inspection, compatible recipe, authenticated,
successful approved tool use and lifecycle evidence are independent fields.
Parser acceptance alone is not package verification; service-name alternatives
remain separate publishers. Synthetic lifecycle tests are a separate evidence set.
Shipped records and their recipe candidates are not working integrations. Real
authorized accounts beyond the recipes marked tested, macOS/Linux hosts and
participant usability remain explicit pending gates.
