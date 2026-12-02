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
32,000. It never comes from the model catalog (plan correction E26). (7) reuses it as is.

## Proposal: one `Limits` per turn, from the window
`context_window.limits_for(window)` returns one frozen `Limits`, computed once when the turn starts and carried on
`TurnRequest`. The tool loop, `turn_tools` and `memory` read it instead of the constants. **No limit is ever below
today's (the floor).**

| Limit | Rule | 8k (local) | 32k (unknown) | 128k (DeepSeek, GPT-4o) | 200k (Claude) | 400k+ (GPT-5, Gemini) |
|---|---|---|---|---|---|---|
| Tool result | 6 % of the window's tokens, at 4 chars a token (0.24 × window, in chars); floor 8,000, cap 32,000; head:tail stays 80:20 | 8,000 | 8,000 | 30,720 | 32,000 | 32,000 |
| History budget | 40 % of the window; floor 3,000; cap **48,000** | 3,276 | 12,800 | 48,000 | 48,000 | 48,000 |
| `turn_tools` block | scales with the history budget ÷ 24,000: lines 20→40, tokens 800→1,600, result text 500→1,000 | today | today | ×2 | ×2 | ×2 |
| `web_search` | the model may ask for `num_results` 1–10; default stays 5 | – | – | – | – | – |
| Tool time limit | a setting, 20 s by default, 10–120 s; tools with their own limit keep it | – | – | – | – | – |

- **Settable.** One setting, `limits` = "by model" (the default) or "fixed" (today's values exactly), plus
  `tool_timeout_s`. "Fixed" is the way back if a model's costs jump; it is read per turn.
- **What doesn't change.** Outside content is still never carried into later turns' history (`turn_tools`'
  allowlist). The full copy of a long result is still saved and readable. An unknown model still gets the
  conservative 32k window.

## The prompt cache
- None of these numbers is in `ANSWER_STABLE_PREFIX` or in a tool's description. I checked `answer_rules.py` and
  `tool_defs/*`.
- `web_search`'s schema gains `num_results` once, the same for every model: one cache change at the upgrade, then
  stable.
- Within a model, `Limits` is constant (the window is per model), so the prefix and the cached history stay byte-stable
  turn to turn. Switching models already starts a new cache. A test pins that `ANSWER_STABLE_PREFIX` and the tool
  schemas are the same for every model and both settings.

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
- **Not covered by the bench: long conversations.** There the history budget rises from 24k to 48k on 128k+ windows: up
  to 24k more input tokens per request once a conversation's history is that long, mostly cached reads. I'll state it
  in tokens per request, and Exec's after-run can add one long-conversation job if wanted.

## Tests
- `limits_for` for each window class, the floor at every limit, and "fixed" giving today's values exactly.
- The tool loop's cut at the model's cap, the head:tail ratio, and the full copy still saved.
- The history budget and `turn_tools` bounds from `Limits`, and outside content still never carried.
- `web_search` with `num_results`: 1–10, the default 5, out-of-range clamped.
- The timeout setting reaches the tool loop; a tool's own limit wins.
- The cache: the prefix and the tool schemas are byte-identical across models and settings.

## Size
About 120 product lines: `context_window` (`Limits`, `limits_for`), `turn_state` (a field), the tool loop (two reads),
`turn_tools` (bounds from `Limits`), `memory` (budget from `Limits`), `web_search`'s schema and clamp, and the two
settings with their API fields. No UI beyond the settings (the setting reads "Use more context on large models";
6 languages). Plus tests.
