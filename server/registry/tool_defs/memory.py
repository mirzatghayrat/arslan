"""The user's second brain and earlier conversations."""
from server.registry.tool import Outside, Tool, Traits

# INB2 (#475 F4): Arslan's own mark on a memory write; it only ever makes the write stricter.
_SENSITIVE_FLAG = {"type": "boolean", "description": "true if private"}


def _recalled(_args: dict | None, result: dict | None) -> Outside:
    """By what it showed. A hit of notes, and no other, says whether one of them marks (`memory_tools_v2.recall`); a passage
    of a material is what stands in a file, and so is what doesn't say. Nothing found is nothing of others'."""
    hits = (result or {}).get("hits")
    told = isinstance(hits, list) and all(
        isinstance(hit, dict) and hit.get("kind") == "memory" and hit.get("marked") is False for hit in hits)
    return "brought" if told else "read"


MEMORY = (
    Tool("recall",
         "Search the user's memory, notes and materials first.",
         {"type": "object",
          "properties": {"query": {"type": "string"},
                         "kind": {"type": "string",
                                  "enum": ["fact", "material", "learning", "note"]}},
          "required": ["query"]},
         traits=Traits(effect="read", parallel=True, outside=_recalled, saves=False)),
    Tool("remember",
         # #1117: the one note that a write may wait (the answer says only "recorded"), within main's length (K7).
         # beta.4 (toolcall): the table offers only what memory_tools_v2.remember accepts (run 914 step 45 sent
         # kind "note" with supersede and was refused); deleting or marking stale is the user's, in Memory.
         # v0.1.69: what they say of themselves unasked has one writer, the reading after the turn.
         "Keep what the user asks, or a learning (may wait in To sort); the rest is read later. "
         "target_id: [<id> vN]. Pasted list: import_memories.",
         {"type": "object",
          "properties": {
              "kind": {"type": "string",
                       "enum": ["fact", "learning", "preference"]},
              "action": {"type": "string",
                         "enum": ["append", "supersede"]},
              "content": {"type": "string"},
              "target_id": {"type": "string"},
              "sensitive": _SENSITIVE_FLAG,
          },
          "required": ["kind", "action", "content"]},
         traits=Traits(effect="local_write", parallel=False, outside="brought", saves=False)),
    Tool("conversation_search",
         "Find what was said in earlier conversations with the user — their own "
         "words and your replies — as original snippets with date and a link. "
         "args: {query, since?, until? (YYYY-MM-DD), limit?}. Use it when the user "
         "refers to something from before (\"what did I say about…\", \"last week we…\").",
         {"type": "object",
          "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 200,
                                   "description": "Words to find, e.g. \"weekly report\" or \"landlord\"."},
                         "since": {"type": "string", "description": "YYYY-MM-DD, optional."},
                         "until": {"type": "string", "description": "YYYY-MM-DD, optional."},
                         "limit": {"type": "integer", "minimum": 1, "maximum": 20}},
          "required": ["query"], "additionalProperties": False},
         traits=Traits(effect="external_write", parallel=False, outside="fetched", saves=False)),
    Tool("memory_note",
         "Edit the two memory sets that are always in view, by entry id. set \"about_you\": "
         "lasting facts and preferences the user asks you to keep, change or drop (what else they say of themselves "
         "is read after the turn, not stored here); set \"notes\": what you learned about this "
         "Mac and setup (paths, tools, quirks). args: {action: add|replace|remove, set, id?, text?, "
         "sensitive?}. Keep entries short. Add sensitive: true for anything private (health, beliefs, "
         "relationships, money); the user is asked first. A recorded entry may wait for the user in "
         "Memory > To sort; one in effect applies next turn. A full set returns its entries so you "
         "can replace or remove one.",
         {"type": "object",
          "properties": {"action": {"type": "string", "enum": ["add", "replace", "remove"]},
                         "set": {"type": "string", "enum": ["about_you", "notes"]},
                         "id": {"type": "string", "description": "Entry id, for replace or remove."},
                         "text": {"type": "string", "maxLength": 600,
                                  "description": "The entry, for add or replace. One short line."},
                         "sensitive": _SENSITIVE_FLAG},
          "required": ["action", "set"], "additionalProperties": False},
         traits=Traits(effect="external_write", parallel=False, outside="brought", saves=False)),
)
