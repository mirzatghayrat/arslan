# Loosening (7): limits scale with the model. Design note, 2026-12-02

For the coordinator and the audit. High review. The cut is the end of 2026-12-06. Product (took it over from the memory
lane after #1071).

## Today (main b903ea7)
| Limit | Where | Value |
|---|---|---|
| A tool result in the model's context | `tool_loop._record_tool_result` (8,000 chars), `tool_outputs.HEAD_CHARS`/`TAIL_CHARS` | 8,000 chars; past it the head (6,000) and tail (1,500), with the full copy on disk for `read_file` |
| History carried into a turn | `context_window.history_budget` | 40 % of the window, between 3,000 and **24,000** estimated tokens |
| Earlier turns' tools in that history | `turn_tools` | 20 lines, 800 estimated tokens, 500 chars of result text (file names only; outside content never) |
| `web_search` results | `WebSearchExecutor` | 5. The executor takes `num_results`, but the schema doesn't offer it |
| A tool's time limit | `turn_state.TOOL_TIMEOUT_S` | 20 s, for tools that don't declare their own; nothing passes another value |

The window comes from `context_window.window_for`: the static family table, local servers at 8,192, unknown models at
32,000. It never comes from the model catalog (plan correction E26). (7) reuses it with one change, found by Exec's
after-run: a `claude` id at a self-hosted address (a usage meter, LiteLLM, a company gateway) keeps Claude's window,
because that is a proxy to Anthropic in practice. Before, it got 8,192 on main too (a 3,276 history budget). Only
where the provider clears old tool results itself (round 2, `memory._window_of`): off that path the window buys only
history (3,276 → 24,000), which is where a local model behind a `claude` alias would overflow, so it keeps the local
guess there. Only `claude` (the coordinator): a self-hosted `gpt-…` id is often a local model aliased as gpt-4, so
**gpt and gemini ids behind a self-hosted proxy keep the local guess, a known limit**. Ollama is always local.

## Proposal: one `Limits` per turn, from the window
`context_window.limits_for(window)` returns one frozen `Limits`. It is set for the turn in a context variable where
`memory.turn_budget` already works out the window (`context_window.use`/`current`), so the tool loop and `turn_tools`
read it in the turn's own task and the tasks it starts. **No limit is ever below today's (the floor).**

**Only where the provider clears old tool results itself** (#1112 high review, `model_step._server_trims`: Claude's
native path). Everywhere else (DeepSeek, GPT, Gemini, Claude through OpenRouter or the legacy path, and background jobs
on those) the in-turn history is bounded locally in characters: `tool_loop._IN_TURN_CHARS` (64k, 96k with web
evidence), a newest batch over 96k delivered partly, and a trim to half the bound. For Chinese text a character is
about a token. Growing that window to hold the bigger results would overflow a 128k model, and not growing it would
drop results and history these turns see today (the review measured both: four parallel 40k outputs on DeepSeek, two
OMITTED; a Chinese history at budget plus one 40k result, two of 48 messages kept). So those turns keep today's limits
exactly (and the history budget's 24k cap). A provider that refuses context editing mid-turn falls back to local
trimming, and results come at today's limits from the next result (one degraded turn is possible on a first refusal). Raising the others needs a token-based
in-turn window: a beta.2 item.

| Limit | Rule | 8k (local) | 32k (unknown) | 128k (DeepSeek, GPT-4o) | 200k (Claude) | 400k+ (GPT-5, Gemini) |
|---|---|---|---|---|---|---|
| Tool result | 6 % of the window's tokens, at 4 chars a token (0.24 × window, in chars); floor 8,000, cap 32,000; head:tail stays 80:20 | 8,000 | 8,000 | 30,720 | 32,000 | 32,000 |
| History budget | 40 % of the window; floor 3,000; cap **48,000** | 3,276 | 12,800 | 48,000 | 48,000 | 48,000 |
| `turn_tools` block | scales with the history budget ÷ 24,000: lines 20→40, tokens 800→1,600, result text 500→1,000 | today | today | ×2 | ×2 | ×2 |
| `web_search` | the model may ask for `num_results` 1–10; default stays 5. The "1–2 broad searches" sentence now says `num_results` widens one: fewer, wider searches, not more of them (the audit) | – | – | – | – | – |
| Tool time limit | a setting, 20 s by default, 10–120 s; a tool's own declared limit wins over it (20 s stays its floor) | – | – | – | – | – |

- **Settable.** Only the tool time limit (Settings › Terminal, 10–120 s). There is no "fixed" switch (the
  coordinator's P1 question): every limit is at or above today's, I couldn't name a user who needs the old values back,
  and one setting less is one less thing to test and explain. The existing `ARSLAN_WORKING_TOKEN_BUDGET` still pins
  the history budget, and with it all of the turn's limits, to today's.
- **The model that answers (the audit).** No turn switches models partway today: `tool_loop._open_turn` picks the
  model once, and the only mid-turn change is the provider refusing context editing, after which `_fit_history` puts
  today's limits back from the next result. But `memory.turn_budget` resolves the model on its own, and a run started inside a turn would
  inherit the outer turn's limits. So the tool loop sets the limits again from the model it actually calls
  (`memory.limits_for_adapter`), and each run's limits end with the run (`context_window.enter`/`leave`, the leave first in the run's cleanup): a run on an
  8k model inside a turn sized for Claude cuts at 8,000, and the outer turn keeps its own.
- **The page note (the audit).** Whatever is cut says how much was left out, where the whole is saved and how to page
  it with `read_file`, at every size: tested one character over the limit and far over it, at the floor (8,000) and at
  the cap (32,000). A result at the limit is whole, with no note.
- **What doesn't change.** Outside content is still never carried into later turns' history (`turn_tools`'
  allowlist). The full copy of a long result is still saved and readable. An unknown model still gets the
  conservative 32k window.

## The prompt cache
- None of these numbers is in `ANSWER_STABLE_PREFIX` or in a tool's description. I checked `answer_rules.py` and
  `tool_defs/*`.
- `web_search`'s schema gains `num_results`, and its description one clause pointing the broad search at it, once and
  the same for every model: one cache change at the upgrade, then stable. The tool table grows by 50 characters
  (K7's budget, 12,670 → 12,720, for review to confirm).
- Within a model, `Limits` is constant (the window is per model), so the prefix and the cached history stay byte-stable
  turn to turn. Switching models already starts a new cache. A test pins that `ANSWER_STABLE_PREFIX` and the tool
  schemas are the same for every model.

## Cost (P2): before and after per everyday job
- **Before:** Exec's baseline on main (Sonnet, 14 jobs ×3, $3.95; per-job $ and steps in Exec's
  `everyday-baseline.md`).
- **After:** one after-run of the same jobs with (7), agreed with Exec on 2026-12-02. It runs from (7)'s branch head (no merge needed), E1–E16 except E5, Sonnet, ×3, a fresh instance per run, the same driver: about 2–3 h and $6–7, capped at the estimate + 20 %. Exec reports per-job pass, $, steps, wall, reply chars and `read_file` paging calls next to the baseline. **The head goes to Exec by the end of 12-04**; 12-05 is the run and the write-up. The set has no multi-turn job, so the history change would need a new job (a separate item).
- **What I expect, to be checked by the run.**
  - The everyday jobs run in a fresh instance, one turn each, so the history budget doesn't come into them.
  - The bigger tool-result cap applies only where a result passes 8,000 chars (the disk audit E4, the config fix E11,
    long command output). Those tool results grow up to 4× on Claude. Later requests in the same turn resend them,
    mostly as cached reads.
  - My guess is +0 to +15 % per job, concentrated in E4, E11 and E12, with fewer `read_file` paging steps where the
    head and tail used to cut the needed part.
  - The before/after is cost and steps per job (the audit), not pass rate.
- **Not covered by the bench: long conversations.** There the history budget rises from 24k to 48k, on Claude's
  native path only, so up to **+24,000 input tokens per request** once a conversation's history is that long.
  - Prices: Claude Sonnet 5, $2 per million input tokens; cache reads about 0.1× ($0.20); 5-minute cache writes about
    1.25× ($2.50).
  - Per request: +$0.048 uncached, +$0.06 written to the cache, +$0.0048 read from it.
  - As the window slides, the oldest history drops off, so a turn's first request usually re-writes the history to the
    cache and the turn's later requests read it.

  Per **20-turn conversation**, with the history at the cap every turn (an upper bound):

  | Requests per turn | All cached reads | Realistic (first request writes, the rest read) | All uncached |
  |---|---|---|---|
  | 1 (a chat turn) | +$0.10 | +$1.20 | +$0.96 |
  | 5 (Exec's median tool turn) | +$0.48 | +$1.58 | +$4.80 |

  A conversation whose history stays under 24k pays nothing extra. The everyday set has no multi-turn job, so this is
  computed, not measured (a measured one needs a new job, a separate item).

## Tests
- `limits_for` for each window class, the floor at every limit, and an unknown model or a pinned budget giving
  today's values exactly.
- The tool loop's cut at the model's cap, the head:tail ratio, and the full copy still saved.
- The history budget and `turn_tools` bounds from `Limits`, and outside content still never carried.
- `web_search` with `num_results`: 1–10, the default 5, out-of-range clamped.
- A run on a smaller model inside a turn sized for a bigger one cuts at its own limit, and the outer turn keeps its
  limits (both directions, through a real `run_native`), also when the run's cleanup raises.
- A `claude` id behind a self-hosted proxy: its family window on the trims path, the local guess off it.
- The page note at the floor and at the cap, one character over and far over; none at the limit.
- The timeout setting reaches the tool loop; a tool's own declared limit wins over it, 20 s its floor.
- The cache: the prefix and the tool schemas are byte-identical across models.

## Size (as built)
About 150 product lines, comments included:
- `context_window`: `Limits`, `limits_for`, the turn's context variable;
- `memory`: sets the turn's limits where it already works out the history budget;
- the tool loop: the cut by the turn's limits, and the time-limit setting read per turn;
- `turn_tools`: bounds from `Limits`;
- `web_search`: the schema and the clamp;
- the setting: server key and API field;
- the web: Settings › Terminal › "Tool time limit (s)", six languages.

Plus tests.
