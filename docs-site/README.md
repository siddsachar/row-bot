# Row-Bot Docs Site

This Docusaurus project is the source for Row-Bot's public documentation. Its
build is synchronized into the generated documentation-owned paths under
`docs/`, which GitHub Pages publishes alongside the hand-curated marketing
pages at the site root.

Do not edit generated files under `docs/docs`, `docs/assets`, `docs/img`,
`docs/pagefind`, or `docs/search` by hand. Change this source and use the
documented build/synchronization workflow. The root marketing files
(`index.html`, `features.html`, `architecture.html`, `research.html`, `contact.html`,
`404.html`, `site.css`, `site.js`, and their media) are deliberately outside
the synchronization script's ownership.

The published site is rebuilt once per release, not in each pull request:
`scripts/cut_release.py` runs `python scripts/docs/publish.py`, which
regenerates the reference pages, builds this site and syncs it into `docs/`.
Pull requests change only this source. To publish a docs fix between releases,
run the same command and open a pull request with the result. The landing page
changes by hand after a release, in a pull request labelled `landing`.

## Local Preview

```powershell
cd docs-site
npm ci
npm run start
```

## Validation

```powershell
python scripts\docs\collect_inventory.py --out docs-build\inventory
python scripts\docs\capture_real_ui_screenshots.py --validate-only
python scripts\docs\validate_public_docs.py
cd docs-site
npm run build:ci
```

A link to a missing anchor only warns in a local build. CI and the release publish build strictly
(`ROW_BOT_DOCS_STRICT=1`), on reference pages regenerated from the code;
`docs-content/MAINTENANCE.md` says how to build that way locally.

### Build-Dependency Audit Note

As of 2026-08-27, `npm audit --omit=dev` reports 17 high-severity dependency
entries that all roll up to two denial-of-service advisories for
`image-size@2.0.2` through Docusaurus's MDX loader:
[GHSA-w3rx-r6r6-pgpr](https://github.com/advisories/GHSA-w3rx-r6r6-pgpr)
and [GHSA-5p2g-fcmc-qvqq](https://github.com/advisories/GHSA-5p2g-fcmc-qvqq).
The audit currently reports no installable fix. This dependency runs while
building the static documentation from repository-owned images; it is not part
of the Row-Bot application runtime or the published static JavaScript bundle.

Do not process unreviewed ICNS, JXL, HEIF, or HEIC files in the documentation
build. Re-run the audit before each release and remove this note as soon as a
compatible patched Docusaurus dependency is available. Do not use a forced
audit fix or an unreviewed fork merely to silence the report.

## Publishable GitHub Pages Output

On a publish, the Docs workflow builds the site in the pinned Linux, CPU
architecture and Node.js container of `.github/workflows/docs.yml` and compares
the checked-in `docs/` tree with it (`sync_github_pages.py --check`). The files
the build owns (`assets/`, `docs/`, `img/`, `oauth/`, `search/`, `llms.txt`,
`llms-full.txt` and `sitemap.xml`) must match byte for byte, except a
hand-curated screenshot, which only has to be there. The Pagefind search index
is compared by shape: its version, its page count per language, how many
fragment, index and metadata files it has, and the names of its runtime,
WebAssembly and style files. The landing page isn't compared. A publish on
Windows with `python scripts/docs/publish.py` passes that check.

The repository's `.gitattributes` keeps documentation build inputs and
generated text output at LF line endings on every platform. Existing Windows
clones created before that policy was added should refresh the affected files
from Git before regenerating the published tree, while preserving or committing
any local documentation edits.

If the check reports a stale file, produce the canonical artifact in that
container; on Windows, with Docker Desktop from the repository root:

```powershell
docker run --rm --platform linux/amd64 --mount "type=bind,src=$PWD,dst=/repo" `
  --env NO_UPDATE_NOTIFIER=1 --env ROW_BOT_DOCS_STRICT=1 node:20.20.2-bookworm `
  bash -lc "ln -sf /usr/bin/python3 /usr/local/bin/python && cd /repo/docs-site && npm ci && npm run build:ci && cd /repo && python scripts/docs/sync_github_pages.py"
```

Run the same command with `sync_github_pages.py --check` after generation, or
let the Docs workflow perform the final Linux check. Commit all resulting
changes under the synchronization-owned paths; do not hand-edit them.

Full screenshot recapture is local-only for now:

```powershell
python scripts\docs\seed_real_app_demo_data.py --scenario full --data-dir docs-build\demo-data
python scripts\docs\capture_real_ui_screenshots.py --scenario full
```
