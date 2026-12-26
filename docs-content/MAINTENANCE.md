# Public documentation maintenance

The docs' sources are the pages in `docs-site/docs`, the metadata in `docs-content/metadata` and the
screenshots in `docs-site/static/img/screenshots`; the site's code and settings are in `docs-site`. Pull
requests change those. The published site in `docs/` is rebuilt once per release (see Publishing), never in a
pull request. `docs-site/README.md` covers
running the site locally and the build container.

## What the metadata says

- `metadata/ui_surfaces.yml` is the coverage map. When a user-facing surface changes, update its docs route
  and either its `screenshot_id` or a short `no_image_reason`.
- `metadata/settings.yml` and `metadata/home_tabs.yml` describe the Settings pages
  (`frontend/src/features/settings/model.ts`) and the Home tabs (`homeTabs` in
  `frontend/src/features/shell/Home.tsx`). The inventory collector fails when a page or tab is added or
  removed without a matching entry.
- `metadata/screenshots.yml` is the only place capture instructions live. Each automated shot has a React
  capture target: a `route` under `/app-v2/`, a `capture_selector` and `expected_text`.
- `metadata/screenshot_policies.yml` marks the exceptions: `hand-curated` shots (kept as they are, checked
  against their approved SHA-256) and `cropped` shots (cut to their `crop_selector`).

## Taking screenshots

The capture script starts a scratch Row-Bot on a seeded demo profile and photographs it with Playwright.
It refuses the normal Row-Bot data folder, seeds neutral demo data, and keeps providers, channels, plugins
and MCP servers in display-only states. Nothing signs in to anything. The scratch app still runs its own
update check, so set `ROW_BOT_INSTALL_COUNT=0` (step 2) to keep it from counting as an install.

1. Build the client first (`npm --prefix frontend run build`), so the shots show the code you are changing.
2. Run the capture with a scratch environment: a scratch `ROW_BOT_DATA_DIR` and `ROW_BOT_WORKSPACE`,
   `ROW_BOT_INSTALL_COUNT=0`, and `HF_HOME` in a scratch folder.

   ```powershell
   uv run python scripts/docs/capture_real_ui_screenshots.py --ids settings-voice chat-export
   ```

   - `--ids` takes stable screenshot ids; without it, every automated shot is taken.
   - `--search-model-cache <folder>` points the demo at a Hugging Face cache that already holds a local
     search model, so Knowledge and Settings show search ready. It never downloads, and it is refused with
     a real profile.
   - `--scenario` picks which shots are taken by their own `scenario`: `full` (the default: every shot),
     `configured`, `first-run`, `projects` or `mobile`. First-run and Projects shots each get their own demo
     profile; the rest share the full one.
   - Desktop frames are 3840×2160, taken at a 1920×1080 viewport at scale 2; phone frames are 390×844 at
     scale 1.
   - A shot without a capture target (route, `capture_selector`, `expected_text`) stops the capture.
3. Look at every changed image at full size: no private data, no misleading state, nothing clipped, text
   legible. Shots inherit `review_status: approved` from the defaults in `screenshots.yml`, so give a new or
   retaken shot `review_status: needs-review` until a person has looked at it.
4. Check the committed images: `uv run python scripts/docs/capture_real_ui_screenshots.py --validate-only`.

Native surfaces (Buddy on the desktop, the tray, installers, OS prompts) can't be captured this way, and
have no screenshot yet: `ui_surfaces.yml` gives each a `no_image_reason`. One added later is `hand-curated`,
taken by hand from a scratch app, never from the owner's own app or windows.

## Checking a change

```powershell
uv run python scripts/docs/validate_public_docs.py
uv run python scripts/docs/build_review_report.py
uv run python scripts/run_test_matrix.py docs
cd docs-site
npm run build:ci
```

- A broken link or Markdown link fails every build.
- A link to an anchor that doesn't exist fails the strict build that CI and the release publish run
  (`ROW_BOT_DOCS_STRICT=1`). A local build warns. The reference pages in `docs-site/docs/reference/generated`
  are committed only at release, so CI's build first regenerates them from the code (without committing
  them) and checks anchors against what readers will get. To build that way locally, run
  `scripts/docs/generate_mdx.py` (it collects the inventory itself), set `ROW_BOT_DOCS_STRICT=1`, and leave
  the regenerated pages out of your commit.
- Generated reference pages name source files (with an anchor where useful), never line numbers, and have
  no edit link. Each records a hash of the whole inventory, which includes every page's title and
  description, so after changing a generated page's own title or description, collect and generate twice.

## Publishing

`scripts/cut_release.py` publishes the docs with each release. It writes the new version into
`src/row_bot/version.py` and into the docs home's "These pages describe Row-Bot X.Y.Z." line, then runs
`scripts/docs/publish.py` (unless it is given `--no-docs`). Publish regenerates the reference pages and the LLM exports, validates the docs,
builds the site strictly with its search index, syncs it into `docs/` and runs the docs tests. The
release-prep pull request carries the result. To publish a docs fix between releases, run
`uv run python scripts/docs/publish.py` and open a pull request with what it changed.

On a publish, the Docs workflow compares the committed site with its own build in the pinned Linux
container (`sync_github_pages.py --check`): the files the build owns byte for byte, except one
hand-curated screenshot, and the search index by shape (`docs-site/README.md` has the details). A publish
on Windows passes it; `.gitattributes` keeps the build's inputs at LF line endings on every platform. If
it ever reports a stale file, rebuild and sync in that container (`docs-site/README.md` has the command).

The landing page (the rest of `docs/`'s root) is never part of a docs publish. It changes by hand after a
release, in a pull request labelled `landing`; the Docs workflow refuses any other change to it.
