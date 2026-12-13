"""Idempotent registry seeding: insert-or-update by key; deletes ONLY explicitly
retired seed keys, and of skills only the rows the seeder planted (D7, v0.1.63):
a user's skill can carry a retired key — import, Capabilities and skill_forge take
any name — so the key alone is not the safety. MCP toolsets use mcp_* keys."""
from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import delete, not_, or_
from sqlalchemy.ext.asyncio import AsyncSession

import arslan.skills
from arslan.skills.skillpack import SkillPack as _SkillPackSpec
from server.db import session as db_session
from server.db.models import SkillPack, Tool, Toolset
from server.registry.seed_catalog import SKILLS, TOOLSETS
from server.registry import skill_trust

logger = logging.getLogger(__name__)

_SEEDS_DIR = Path(arslan.skills.__file__).parent / "bundled"   # C9: moved out of arslan/spawn (C7 deleted it)

# ── Retirement lists (2026-07 open-source curation) ────────────────────────────
# Seed keys that used to ship in the catalog and must be removed from existing
# DBs on boot. ONLY keys listed here are ever deleted; the seeder never deletes
# anything else. Keep entries forever (deletion is idempotent on absent keys).
RETIRED_SKILL_KEYS: tuple[str, ...] = (
    # integration placeholders (no method body; the integration never existed)
    "apple-notes", "apple-reminders", "findmy", "imessage", "himalaya",
    "airtable", "google-workspace", "maps", "notion", "nano-pdf", "obsidian",
    "xurl", "gif-search", "polymarket", "manim-video", "ascii-video",
    "audiocraft-audio-generation", "huggingface-hub", "segment-anything-model",
    "weights-and-biases", "llama-cpp", "serving-llms-vllm",
    "evaluating-llms-harness", "openhue", "comfyui", "jupyter-live-kernel",
    # unclear / redundant / infeasible
    "dogfood", "heartmula", "songsee", "popular-web-designs", "powerpoint",
    "ocr-and-documents", "codebase-inspection", "yuanbao-groups",
    "macos-computer-use", "teams-meeting-pipeline", "touchdesigner-mcp",
    # C9 (v0.1.63, U13 item 3): every bundled skill but skill-creator and designed-html-report.
    # D7 makes this delete only the seeder's rows; a user's skill of the same key stays.
    "writing-skills", "brainstorming", "receiving-code-review", "resolving-merge-conflicts",
    "domain-modeling", "sector-overview", "competitive-analysis", "comps-analysis",
    "idea-generation", "deck-authoring", "internal-comms", "brand-guidelines", "frontend-design",
    "theme-factory", "canvas-design", "algorithmic-art", "claude-code", "codex", "opencode",
    "architecture-diagram", "ascii-art", "baoyu-infographic", "claude-design", "design-md",
    "excalidraw", "humanizer", "p5js", "pretext", "sketch", "songwriting-and-ai-music",
    "github-auth", "github-code-review", "github-issues", "github-pr-workflow",
    "github-repo-management", "youtube-content", "arxiv", "blogwatcher", "llm-wiki",
    "research-paper-writing", "verification-before-completion", "finishing-a-development-branch",
    "mcp-builder", "webapp-testing", "codebase-audit", "node-inspect-debugger", "plan",
    "python-debugpy", "requesting-code-review", "simplify-code", "spike", "systematic-debugging",
    "test-driven-development",
)
RETIRED_TOOLSET_KEYS: tuple[str, ...] = (
    "discord", "discord_admin", "spotify", "x_search", "home_assistant",
    "cross_platform_messaging", "image_generation", "video_generation",
    "video_analysis", "vision_analysis", "text_to_speech", "code_execution",
    "mixture_of_agents", "task_delegation", "memory", "clarifying_questions",
    "browser_automation", "terminal_processes", "cron_jobs", "computer_use",
    "context_engine", "yuanbao",
    # C3a (v0.1.63): render_deck had no caller (the deck skill went with C9); these three
    # toolsets' tools never had an executor.
    "deck", "session_search", "skills_management", "task_planning",
    # SUB6 (v0.1.64): its one tool went; sub-sessions (start_sub_session) take its place.
    "task_collaboration",
)
# One retired row inside a toolset that stays, named with its toolset: a row of the same key
# anywhere else is not the seeder's and is never deleted (D7's lesson, for tools).
RETIRED_TOOLS: tuple[tuple[str, str], ...] = (
    ("file_operations", "patch"),     # C3a: no executor; edit_file is the tool that edits
)


def _skill_body(key: str) -> str | None:
    """Read the SKILL.md body for a seeded skill key, or None if absent/unparseable.
    Catalog tuple stays authoritative for metadata; the file provides ONLY the body."""
    md = _SEEDS_DIR / key / "SKILL.md"
    if not md.exists():
        return None
    try:
        return _SkillPackSpec.from_skill_md(md.read_text(encoding="utf-8")).body or None
    except Exception as exc:  # noqa: BLE001
        logger.warning("seed skill body parse failed for %s: %s", key, exc)
        return None


# D7: a skill row the user brought in, whatever its key. Every SkillPack writer but the seeder
# leaves one of these: skill_import "imported"; capability_flow a source_id; skill_forge (the
# create_skill card and expert_conversion) the category "authored" or "authored-outside" (v0.1.64
# CAP2a). A skill promoted from Skill Forge before CAP2a got one of those in migration 0077 (CAP2b).
# The discovery centre (removed in v0.1.64 CAP1a) left "gh-" keys, which no retired key is (tested);
# migration 0080 marked those rows outside ("imported" or "authored-outside"), so they are one of the above.
_USERS_SKILL = or_(
    SkillPack.category.in_(skill_trust.USER_CATEGORIES),          # the marks, in one place (#519 review)
    SkillPack.source_id.is_not(None),
)


def _yields_to_users_row(row: SkillPack) -> bool:
    """Review of #1147 (P2): a key added to the catalog may already be the user's own skill (create_skill or an
    import took it while it was free, as `html-report` was before v0.1.66). The seeder never overwrites that row: the
    user's skill stays, and the bundled one yields to it. A row from ~/.agents/skills (OTHER_TOOL) is the exception:
    the folder never shadows a skill Arslan has, and agent_skills' change check skips seeded keys, so that row kept
    under a seeded key would run with its folder unchecked. It takes the bundled skill, as before; the folder stays."""
    return skill_trust.has_users_mark(row) and row.category != skill_trust.OTHER_TOOL


async def _retire_removed_seeds(db: AsyncSession) -> None:
    """Delete retired seed rows (and the retired toolsets' tools). Idempotent;
    touches ONLY the literal keys above, and of skills only the seeder's own rows."""
    await db.execute(delete(Tool).where(Tool.toolset_key.in_(RETIRED_TOOLSET_KEYS)))
    for toolset_key, key in RETIRED_TOOLS:
        await db.execute(delete(Tool).where(Tool.key == key, Tool.toolset_key == toolset_key))
    await db.execute(delete(Toolset).where(Toolset.key.in_(RETIRED_TOOLSET_KEYS)))
    await db.execute(delete(SkillPack).where(SkillPack.key.in_(RETIRED_SKILL_KEYS), not_(_USERS_SKILL)))


async def seed_registry_with(db: AsyncSession) -> None:
    """Upsert the full catalog into the given session. Reclassifications ship as
    code changes and are applied on restart; rows are deleted ONLY via the
    explicit retirement lists (user grants may reference everything else)."""
    await _retire_removed_seeds(db)
    for ts in TOOLSETS:
        row = await db.get(Toolset, ts["key"])
        if row is None:
            row = Toolset(key=ts["key"])
            db.add(row)
        row.name = ts["name"]
        row.description = ts["description"]
        row.tier = ts["tier"]
        row.status = ts["status"]
        row.backend_note = ts.get("backend_note")
        for tkey, tdesc, ttier, tstatus in ts.get("tools", []):
            trow = await db.get(Tool, tkey)
            if trow is None:
                trow = Tool(key=tkey, toolset_key=ts["key"])
                db.add(trow)
            trow.toolset_key = ts["key"]
            trow.description = tdesc
            trow.tier = ttier
            trow.status = tstatus
    for key, name, category, description, tier, status in SKILLS:
        srow = await db.get(SkillPack, key)
        if srow is None:
            srow = SkillPack(key=key)
            db.add(srow)
        elif _yields_to_users_row(srow):
            continue
        srow.name = name
        srow.category = category
        srow.description = description
        srow.tier = tier
        srow.status = status
        srow.body = _skill_body(key)
    await db.commit()


async def seed_registry() -> None:
    """Upsert the full catalog using the app's default session factory."""
    async with db_session.AsyncSessionLocal() as db:
        await seed_registry_with(db)
