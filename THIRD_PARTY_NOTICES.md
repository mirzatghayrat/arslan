# Third-Party Notices

Arslan bundles or adapts content and code that originates from third-party open-source
projects. Each retains its original license; this file provides the attribution those
licenses require. It ships inside the app as `Arslan.app/Contents/Resources/THIRD_PARTY_NOTICES.md`
(0.1.63+), beside Arslan's own `LICENSE`. Where a file was adapted (not copied verbatim), the change is noted in
that file's `source:` frontmatter, and the significant-change requirement of Apache-2.0
is satisfied here + there.

Verified licenses are recorded below with the date verified. **Nothing from a source is
bundled until its license is verified and permits redistribution.**

### On the skills marked `authors: Arslan`

A `SKILL.md` without a `source:` line was written for this repository. That claim is about
**the text of the file**, nothing more: the methods and tools a skill names belong to their
owners. If you recognise your work in a skill that carries no `source:` line, open an issue,
and the attribution will be added.

---

## Skills — `arslan/skills/bundled/<skill>/SKILL.md`

Since v0.1.63 (C9) Arslan ships its own few skills (three since v0.1.66); the others it used to bundle were retired, with
their sources' notices. A user's own and imported skills keep their own licences
(`skill_import` checks each at install).

- `designed-html-report`: `authors: Arslan`, written for this repository.
- `html-report`: `authors: Arslan`, written for this repository (v0.1.66, #1144).
- `skill-creator`: **adapted** from anthropics/skills (below).

### anthropics/skills — Apache License 2.0 (re-verified 2026-10-21)
- Copyright 2026 Anthropic, PBC. <https://github.com/anthropics/skills>
- The repository has **no top-level LICENSE**; each skill carries its own `LICENSE.txt`, and
  the document skills `docx`, `pdf`, `pptx`, `xlsx` are source-available, not open source
  (the repository README). `skills/skill-creator/LICENSE.txt` is Apache-2.0, checked at commit
  `dbd4588f9e1033efb41dad4bef2f7947c8993d44` (2026-10-21).
- `skill-creator` is **adapted** (the user's decision, 2026-10-21: Arslan's adaptation stays):
  shortened and translated; Anthropic's version depends on Claude Code's eval tooling (`claude -p`,
  sub-agents, an eval viewer, scripts), which was removed, and only the methodology was ported to
  Arslan's SKILL.md format.
- Apache-2.0 §4, as met here:
  - the licence text ships beside the skill, as `arslan/skills/bundled/skill-creator/LICENSE.txt`
    (upstream's file, byte for byte, at the commit above);
  - the changed file says so at the top of its body, with source and commit;
  - this notice keeps upstream's copyright line.

---

## Persona seeds — the 249-persona library

### msitarzewski/agency-agents — MIT License (verified 2026-07-01)
- Copyright (c) msitarzewski. <https://github.com/msitarzewski/agency-agents>
- Source recorded in the DB as `agency-agents@<commit>`. MIT requires retaining the copyright +
  permission notice — the MIT text reproduced under Terminal command reading below applies,
  with this project's copyright line.
- Used as the persona-seed library (identity references composed into spawns; curation-only —
  imported into the `persona_seeds` table, never redistributed as standalone files).

---

## Bundled computation runtime (desktop 0.1.38+)

The desktop build stages uv-managed standalone CPython and the lockfile-resolved
`sandbox` dependency group (NumPy, pandas, Matplotlib and their dependencies).
The runtime is copied without stripping its `lib/python3.11/LICENSE.txt`, wheel
`*.dist-info` license files, or bundled font notices. These notices travel inside
`Contents/Resources/sidecar/python_runtime` with the binaries they describe.
Exact distributions and hashes are recorded in `uv.lock`; the source staging
procedure is `packaging/stage_python_runtime.py`.

The optional browser runtime's setup installs the separately integrity-locked Playwright MCP
and Chromium Headless Shell runtime only after the user requests setup. It is not
copied into the desktop bundle. The installation retains upstream package and
browser notices; see `server/resources/browser_runtime/package-lock.json`.

---

## Capability catalog — `server/registry/seed_catalog.py`

### NousResearch/hermes-agent — MIT License
- <https://github.com/NousResearch/hermes-agent>, Copyright (c) 2025 Nous Research; the license
  text is in the next section.
- The capability catalog (`server/registry/seed_catalog.py`) began as Hermes' toolset catalog.
  Checked against `toolsets.py` and `website/docs/reference/toolsets-reference.md` at commit
  `f1d62772923e06faa5fbbaf4fa0b0589dbd75577` (2026-10-21, C9): what remains is shared tool
  names (`read_file`, `write_file`, `patch`, `search_files`, `session_search`, `skills_list`,
  `skill_view`, `skill_manage`, `todo`, `web_search`, `web_extract`) and how some of them are
  grouped. The toolset names and every description are Arslan's own wording.
- 0.1.48–0.1.63 vendored Hermes' `tools/approval_detection.py` and `ansi_strip.py` under
  `arslan/vendor/hermes/`. 0.1.63 replaced them with Arslan's own `shell_text.py` (S2b-1) and
  removed the copy (S2b-2).

## Terminal command reading — `server/services/shell_text.py` (0.1.63+)

### NousResearch/hermes-agent — MIT License (verified at the source 2026-10-22)
- `server/services/shell_text.py` is adapted from Hermes Agent's `tools/approval_detection.py`
  and `tools/ansi_strip.py` at commit `6b2fe92af66a95ea6a5caa309e05c5643cdd79de`: the quote-aware
  shell scanner, command starts and command words, `-c` and program-option payloads, quote and
  grep-pattern masks, and command-word deobfuscation. The hard floor in
  `server/services/terminal_policy.py` (layer ①) is adapted from the same file's hardline rules.
- The vendored copy (`arslan/vendor/hermes/`) was removed in 0.1.63; this notice stays.

```
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## The desktop cat — `Arslan.app/Contents/Helpers/ArslanCat.app` (`desktop/cat/`)

### Inigo Quilez's articles — MIT License (verified at the source 2026-12-29)
- Copyright (c) Inigo Quilez. <https://iquilezles.org/articles/> puts the code snippets of his articles under the MIT License.
- **Adapted (shortened):** two shader functions in `desktop/cat/src/shader.js`, the smooth minimum
  (<https://iquilezles.org/articles/smin>) and the distance to a triangle (<https://iquilezles.org/articles/distfunctions2d>).
- The full notice is at the top of that file, which the helper carries in its page.
- The rest of `desktop/cat/` is a copy of the user's own project [comma](https://github.com/mirzatghayrat/comma), Apache License 2.0
  (`desktop/cat/LICENSE`).

## Arslan Hands — `Arslan.app/Contents/Resources/hands/` (desktop 0.1.53+)

### lahfir/agent-desktop — Apache License 2.0 (verified 2026-10-03)
- <https://github.com/lahfir/agent-desktop>, Copyright its authors. The LICENSE file was
  read at the source (tag `v0.9.4`, commit `a4a695fdd1f673426579696c7e17074910e799fc`; read again
  unchanged at upstream main `9d7ba42a94bc4ec018e624f3033602188f64af63`, 2026-10-09):
  the Apache License, Version 2.0, unmodified. Upstream ships no NOTICE file.
- Built from our fork `mirzatghayrat/agent-desktop` at the commit pinned in
  `packaging/hands/agent-desktop.pin`: upstream main `9d7ba42a` (v0.9.4 plus four commits), plus
  commits that vendor its dependencies, plus **one change by Arslan** (2026-10-10: a complete app
  inventory leaves out an application whose process is gone). The fork's `ARSLAN-FORK.md` lists
  it, each changed file says so in its first lines (Apache-2.0 §4(b)), and the bundled `NOTICE`
  says the build carries Arslan's changes. The binary ships beside the helper, as `hands/agent-desktop` next
  to `hands/Arslan Hands.app` in Arslan.app's Resources; its LICENSE ships in the helper as
  `Arslan Hands.app/Contents/Resources/LICENSE-agent-desktop`, with a `NOTICE`.
- Its Rust dependencies (62 crates, vendored in the fork) are MIT, Apache-2.0, MIT OR
  Apache-2.0, Unlicense OR MIT, or include Unicode-3.0; `cargo deny check` (licenses,
  bans, sources, advisories) gates every CI run and therefore every release.
- Arslan's own helper `arslan-hands` (`desktop/hands/`) depends only on serde, serde_json
  and libc (MIT OR Apache-2.0).

## The second ear of a call — `Arslan.app/Contents/Resources/listen/ear/`

### handy-computer/transcribe.cpp — MIT License (verified 2026-12-25)
- <https://github.com/handy-computer/transcribe.cpp>, release v0.6.0, the archive pinned by its SHA-256 in `packaging/build_ear.sh`.
  Its libraries ship unchanged but for the app's signature; its header is `packaging/listen/ear/transcribe.h`.
- It contains ggml, miniz and the Silero VAD, each under the MIT License. All four licence texts ship beside the libraries, in
  `listen/ear/licenses/`.
- The model, Transcribe 2 (Cohere, Apache-2.0), is not part of the app. Arslan fetches it, when its user presses for it, from
  <https://huggingface.co/handy-computer/cohere-transcribe-2.0-gguf>, whose page names the same licence; the revision and the
  SHA-256 are pinned in `server/services/voice/ear_model.py`.

## The voice of a call that is made on this Mac — `Arslan.app/Contents/Resources/listen/mouth/`

### microsoft/onnxruntime — MIT License (verified 2026-12-28)
- <https://github.com/microsoft/onnxruntime>, release v1.32.0, the archive pinned by its SHA-256 in `packaging/build_mouth.sh`.
  Its library ships unchanged but for the app's signature. Its licence and the notices of what it contains ship beside it, in
  `listen/mouth/licenses/`.
- The voice, Kokoro v1.0 (hexgrad, Apache-2.0), with its English word list, is not part of the app. Arslan fetches four files,
  when its user presses for them, from <https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_0>; the revision and the SHA-256
  of each are pinned in `server/services/voice/kokoro.py`. Whose word the licence is (read 2026-12-29): hexgrad's model card,
  <https://huggingface.co/hexgrad/Kokoro-82M>, states Apache-2.0 for the model. The repository the files come from has a
  `LICENSE` file, Apache-2.0, that names no holder; neither page names a licence for the single voices or the word list.
- `model.onnx` and `voices.bin` are conversions that hexgrad did not publish (all of this read 2026-12-29, nothing run):
  - `voices.bin`: by the README of the repository it is fetched from, made from hexgrad's `voices` with
    `generate_voices_bin.py`, in `scripts/kokoro/v1.0` of <https://github.com/k2-fsa/sherpa-onnx> (Apache-2.0).
  - `model.onnx`: the publisher's page, <https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/kokoro.html>, says that it is
    from <https://github.com/taylorchu/kokoro-onnx/releases/tag/v0.2.0>, a repository under the MIT License. The README names
    `add_meta_data.py` for the data added to it. Beyond that nobody says how the pinned file was made.
  - Both are fetched from a repository under Apache-2.0, the same licence as hexgrad's.
- The model card names two sets of recordings under CC BY that the model was trained on, among others: Koniwa (Japanese,
  CC BY 3.0) and SIWIS (French, CC BY 4.0). Arslan uses none of the Japanese or French voices.
  - `lexicon-us-en.txt`: by the publisher's script (`scripts/kokoro/v1.0/generate_lexicon_en.py` in k2-fsa/sherpa-onnx) made
    from `us_gold.json` and `us_silver.json` of hexgrad/misaki (Apache-2.0) and two entries of its own, without espeak-ng.
  - The script was read, not run again: that the file is its output is the publisher's word.
- Not used, and not to be added: sherpa-onnx's own library, which contains espeak-ng (GPL-3.0), and `espeak-ng-data`.

## The Public Suffix List — inside the sidecar, as `tld/res/effective_tld_names.dat.txt` (0.1.64+)

### publicsuffix/list — Mozilla Public License 2.0 (verified at the source 2026-11-14)
- <https://publicsuffix.org/list/>, kept at <https://github.com/publicsuffix/list>: its `LICENSE` is the
  Mozilla Public License 2.0 (GitHub reads it as `MPL-2.0`), and the list file states that licence and where
  to get it in its first lines.
- NET-a's sandbox network judgement (`server/services/net_policy.py`) reads it to tell a public suffix, a
  name anyone can have a site under, from a site. The copy is the one the `tld` package bundles (0.13.2,
  locked in `uv.lock`): the list at upstream commit `a7621207f34b3a739a5cfb2c47a518b0b9054fe6`
  (`VERSION: 2026-03-06_02-20-37_UTC`), byte for byte but for the three lines publicsuffix.org adds when it
  publishes the file (a blank line, `VERSION` and `COMMIT`); sha256
  `abf32ce9987d505b89765d76f35760543851235508f1f426b5b259a2062b5f68`, the same as the file at tld's tag
  `0.13.2`. It ships unmodified, and is its own Source Code Form, with its licence notice.
- `tld` itself is licensed under GPL-2.0, LGPL-2.1 or MPL-1.1, at the recipient's option (its `LICENSE.rst`
  at tag `0.13.2`). NET-a reads only the list file; it never calls tld's code.

## The published context windows — `arslan/llm/published_windows.py` (0.1.69+)

### anomalyco/models.dev — MIT License (verified at the source 2026-12-30)
- <https://github.com/anomalyco/models.dev>, published at <https://models.dev/api.json>: its `LICENSE` is the MIT License.
- `scripts/refresh_published_windows.py` takes from it the context window of each model a user can pick in Settings, by
  provider and model id, and nothing else. The file it writes says when the list was read and its sha256.

```
MIT License

Copyright (c) 2025 models.dev

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
