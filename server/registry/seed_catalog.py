"""Arslan's capability catalog, seeded into the registry (spec §1.3). It began as the Hermes
toolset catalog (NousResearch/hermes-agent, MIT); what remains from it is shared tool names and
grouping, credited in THIRD_PARTY_NOTICES.md (checked at source, C9). Descriptions are Arslan's.

Pure data. Tier principle: real-world side-effect risk — data/results in = safe;
state changed in the world (filesystem writes, sends, execution, physical
devices) = orchestrator. EXCLUDED (never registered): godmode, obliteratus,
hermes-agent, hermes-agent-skill-authoring.

2026-07 curation (open-source honesty pass): the catalog now ships ONLY entries
that are real — wired toolsets, wire-candidates we intend to wire, and skills
with an actual SKILL.md method body (plus the orchestrator-tier coding-delegation
skills, kept as transparent catalog entries per decision §9). Integration
placeholders and Hermes-bound/infeasible entries were removed; their keys are
retired from existing DBs by the seeder's retirement list (see seeder.py).
"""
from __future__ import annotations

# Each toolset dict: key, name, description, tier, status, optional backend_note,
# and tools: list of (key, description, tier, status) tuples.
TOOLSETS: list[dict] = [
    {
        "key": "task_recovery", "name": "Task Recovery",
        "description": "Inspect saved progress and prior outputs of the current task only.",
        "tier": "orchestrator", "status": "wired",
        "tools": [("task_progress", "Read the current task's saved progress and owned prior outputs.",
                   "orchestrator", "wired")],
    },
    {
        "key": "web_search_scraping",
        "name": "Web Search & Scraping",
        "description": "web_search, web_extract — live web data in.",
        "tier": "safe",
        "status": "wired",
        "tools": [
            ("web_search", "Search the web; returns titles/urls/snippets.", "safe", "wired"),
            ("web_extract", "Fetch a URL and extract readable text.", "safe", "wired"),
        ],
    },
    # Wire-candidate: kept catalogued (assignable only once a tool is wired).
    {
        "key": "file_operations",
        "name": "File Operations",
        "description": "Read & search files (write is orchestrator-tier).",
        "tier": "safe",
        "status": "registered",
        "tools": [
            ("read_file", "Read a file.", "safe", "registered"),
            ("search_files", "Search files.", "safe", "registered"),
            ("write_file", "Write a file.", "orchestrator", "registered"),
            ("move_to_trash", "Move items to the Trash.", "orchestrator", "registered"),
        ],
    },
    {
        "key": "charting",
        "name": "Charting",
        "description": "render_chart — turn structured data into a rich interactive chart "
                       "(line, bar, area, pie, scatter, radar, funnel, gauge, heatmap).",
        "tier": "safe",
        "status": "wired",
        "tools": [
            ("render_chart", "Render an interactive chart from structured data. type=one of "
             "line|bar|area|pie|scatter|radar|funnel|gauge|heatmap; x=labels, "
             "series=[{name,values}]; optional stacked/horizontal/smooth, y=row labels for heatmap. "
             "Shown to the user.", "safe", "wired"),
        ],
    },
    {
        "key": "code_sandbox",
        "name": "Code Sandbox",
        "description": "run_python — execute Python in a local sandbox (no network, scrubbed env, "
                       "numpy/pandas/matplotlib preinstalled). Lets spawns compute, not just talk.",
        "tier": "safe",
        "status": "wired",
        "tools": [
            ("run_python", "Run Python code in a local sandbox and get stdout/stderr back. "
             "Pass {code}, OR {skill_script: '<skill-key>/<file>.py'} to run a script bundled "
             "with an imported skill. print() your results — stdout is the return channel. "
             "No network (fetch data via web_search/web_extract first, embed it in the code); "
             "numpy/pandas/matplotlib preinstalled; ~15s limit; files written land in a "
             "throwaway dir (names reported).", "safe", "wired"),
            ("read_skill", "Read the full body (or one section) of a skill you're equipped with. "
             "Pass {key:'<skill-key>'} for the whole thing, or {key, section:'## Heading'} for one "
             "section. Use this when an injected technique block is summarized/truncated.",
             "safe", "wired"),
        ],
    },
    {
        "key": "second_brain",
        "name": "Second Brain",
        "description": "recall — search the user's memory; remember — write to it "
                       "(append/supersede; marking stale and deleting are the user's, in Memory).",
        "tier": "safe",
        "status": "wired",
        "tools": [
            ("recall", "Search the user's memory (facts about them, learned notes) and their "
             "notes and materials; return active matches with provenance.", "safe", "wired"),
            ("remember", "Write to the user's memory: save a fact, a learned note or a preference, "
             "or supersede an outdated entry. Marking stale and deleting are the user's, "
             "in Memory.", "safe", "wired"),
            ("conversation_search", "Search earlier conversations and return original snippets "
             "with date and an in-app link (0.1.52).", "safe", "wired"),
            ("memory_note", "Edit the always-in-view memory by entry id: \"About you\" and Arslan's "
             "notes about this Mac and setup (0.1.52).", "safe", "wired"),
        ],
    },
    {
        "key": "skill_authoring",
        "name": "Skill Authoring",
        "description": "create_skill — save a way of working as one of the user's skills; the user "
                       "sees the whole SKILL.md on a card and decides (v0.1.64 CAP2a).",
        "tier": "safe",
        "status": "wired",
        "tools": [
            ("create_skill", "Save a SKILL.md as the user's skill after they approve it on a card; "
             "text only, no scripts or attached files.", "safe", "wired"),
        ],
    },
]

# (key, name, category, description, tier, status)
_S = "safe"
_O = "orchestrator"
_REG = "registered"
SKILLS: list[tuple[str, str, str, str, str, str]] = [
    # C9 (v0.1.63, U13 item 3): Arslan ships its own few skills; the other 53 are retired (seeder.py). #1144 adds html-report.
    # META (adapted from anthropics/skills, Apache-2.0; see THIRD_PARTY_NOTICES.md)
    ("skill-creator", "skill-creator", "meta",
     "Package a reusable method into a high-quality SKILL.md; lets users/Arslan self-author skills.", _S, _REG),
    # CREATIVE (Arslan's own). #1144 (the user's decision, 12-04): reports are compact by default (html-report); the
    # designed style is read only when the user asks for it. The index shows each description's first 100 characters.
    ("designed-html-report", "designed-html-report", "creative",
     "Designed HTML report: only when the user asks for a designed or styled page; else html-report.", _S, _REG),
    # beta.4 (the user's T2, 2026-12-12) moves here with #1144: the condition leads the 100 characters the list shows.
    ("html-report", "html-report", "creative",
     "HTML report, only when the user asks for a report, page or document; compact by default.", _S, _REG),
]
