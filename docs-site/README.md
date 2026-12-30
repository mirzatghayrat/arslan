# Docs source (aralem.dev/arslan/docs/)

The technical docs are built from this folder.

| Language | Built to | Served at |
|---|---|---|
| English (default) | `docs/docs/index.html` | https://aralem.dev/arslan/docs/ |
| Chinese | `docs/docs/zh/index.html` | https://aralem.dev/arslan/docs/zh/ |

```bash
python3 docs-site/build.py
```

| Path | What it is |
|---|---|
| `sections/<lang>/NN-*.html` | One chapter each, as an HTML fragment. Every language has the same files, section ids and links; the build refuses a mismatch. `{{source:path\|label}}` becomes a GitHub link pinned to the baseline commit. |
| `baseline.json` | The release the text was checked against: version, commit, check date, and the hero stats for each language. |
| `data/versions.json`, `data/prereleases.json` | Release data. Chapter 16 holds the rendered version table in each language. |
| `build.py` | The page shell, the styles that match the project site, the per-language page text (`LANGS`) and the language switch. It also recolours the chapters' light diagrams for the dark page. |

## When a release ships

1. Add the new version to chapter 16 in every language, as a row in `#version-table`. The build puts the newest row on top.
2. Update the chapters whose behaviour changed, in every language. Write what shipped, and mark anything after the release as later.
   Add each beta to `data/prereleases.json` with status `published_prerelease`, whatever GitHub's own prerelease flag says: the timeline draws it as a beta, and the counts in chapters 16 and 17 treat it as one.
3. Every claim must be checked against the released code. Open the file you link; do not copy from release notes alone.
4. Set `baseline.json` to the new version, commit and date.
5. Run `python3 docs-site/build.py`. It warns when `baseline.json` lags `desktop/src-tauri/tauri.conf.json` (between a version bump on main and its release, that warning is expected).

## Adding a language

1. Copy `sections/en/` to `sections/<lang>/` and translate it. Keep every id, `{{source:}}` path and link.
2. Add an entry to `LANGS` in `build.py`, and the hero stats to `baseline.json`.
3. Rebuild. The language switch and the `hreflang` links pick it up.

## History

- Drafted in Chinese by Codex on 2026-10-07 (17 chapters, baseline v0.1.53).
- Audited claim by claim against `efc1c271` and restyled to match the site on 2026-10-08.
- Translated to English on 2026-10-08; English became the default.
- Updated to v0.1.54 (`ebf438dc`) on 2026-10-08: terminal gate, Bridge pairing/Touch ID, delivery evidence, version row.
- Six languages on 2026-10-08: German, Japanese, Spanish and Turkish from Codex's translations of the 2026-10-07 Chinese draft, with every block that the audit or 0.1.54 changed retranslated from the current English (structure checked against `sections/en/`). The language switch became a menu.
- Updated to v0.1.55 (`81c0028c`) on 2026-10-08 in all six languages: one queue / Inbox / Island answers, learning rules, capability switches, delivery evidence, version row.
- Updated to v0.1.56 (`e1313003`) on 2026-10-09 in all six languages: projects (board, levels, evidence), Hands at-most-once, delivery evidence, version row.
- Updated to v0.1.57 (`ad2f87c8`) on 2026-10-09 in all six languages: capabilities that grow (find, ask, install, scan, sandbox, test), migration 0064, 52 platform cases, delivery evidence incl. the failed tag run, version row.
- Updated to v0.1.60 (`8b6d3cff`) on 2026-10-11 in all six languages, covering 0.1.58–0.1.60: the workbench reader, chat liveness / queue / reply language, Off closing Desktop/Documents/Downloads to commands, Hands v2 (one window's picture, batches, borrowing the front, visiting another desktop, takeover with a yes, approvals), unpairing from the iPhone, agent-desktop now from a pinned fork with one Arslan change, migration 0066, 54 platform cases, delivery evidence (0.1.58/0.1.59 cut from release branches), three version rows.
- Updated to v0.1.63 (`9bbb6ad6`) on 2026-10-27 in all six languages, covering 0.1.61–0.1.63: one approval card everywhere, MCP servers that start themselves, long commands and "needs your check", MCP tool descriptions, link-safe file writes, every new command asks by default, scheduled tasks run no commands, steering, streaming, parallel reads, undo checkpoints, on-demand tools, the dollar cap, the locked-down desktop server, expert-era code removed, 60 platform cases, delivery evidence (0.1.62 cut from a release branch; 0.1.63's tag push started no CI run), three version rows; plus the site home page and the six READMEs.
- Chapters 11 and 13 brought to v0.1.64 (`23950bf5`) on 2026-11-29 in all six languages: what 0.1.64 shipped and its known limits, the real-Mac sandbox measurement, the per-file macOS pins (1,007 cases in 68 files), delivery evidence (tag push started no CI run), and the update-state link moved to its 0.1.64 line.
- Updated to v0.1.65 (`cc7ae6a8`) on 2026-11-30 in all six languages: the reader's new option and launcher forms and its stated gaps, install requests going through `find_capability`, the quick ask's tool list, scheduled fires into a busy conversation, `recall`'s note kind, delivery evidence (tag push started no CI run), the version row; chapters 01, 12 and 17, which had stayed at v0.1.63, moved to the new baseline; plus the site home page and the six READMEs, which had skipped v0.1.64.
- Updated to v0.1.67 (`4fd55e4d`) on 2026-12-22 in all six languages, covering 0.1.66 and 0.1.67: the version table (68 tags, 67 releases and 16 public betas; GitHub lists the ten 0.1.66 and 0.1.67 betas as ordinary releases, the docs count and show them as betas), history, architecture, runtime, data, tools, security, mobile, delivery, quality, blueprint, glossary, FAQ, the stack versions and the source baseline; plus the site home page and the six READMEs. Behaviour claims were checked against the code; nothing was run as a packaged app for this update.
- Updated to v0.1.68 (`180a1879`) on 2026-12-24 in all six languages: the delete tool and its card, what undo says it cannot bring back, erasing a run's details and deleted text leaving the search indexes, notes in your own words and corrections, credential files and secrets in a call's line, the cards' one shape, failed turns, the Progress page, the sandbox fixes, migrations 0111 and 0112, Vite 6.4.6, delivery evidence (CI passed on its second attempt; the tag push started no CI run), the version row (69 tags, 68 releases and 18 public betas, the two 0.1.68 betas listed by GitHub as ordinary releases); plus the site home page and the six READMEs. Behaviour claims were checked against the code; nothing was run as a packaged app for this update.
- Updated to v0.1.69 (`9f291cae`) on 2026-12-29 in all six languages: slow commands in the background and what Stop reaches, the doubled work budgets, one-time tasks and the Reminders app, documents read by Arslan, what is running, notes that take effect at once, the rules for sites and sign-ins, the network off outside the sandbox, the window's rail, tabs and Settings, migrations 0113 to 0118, delivery evidence (cut from `release/0.1.69`; the release run passed on its second attempt; the tag push started no CI run), the version row (70 tags, 69 releases and 22 public betas, the four 0.1.69 betas listed by GitHub as ordinary releases); plus the site home page and the six READMEs. Behaviour claims were checked against the code; nothing was run as a packaged app for this update.
