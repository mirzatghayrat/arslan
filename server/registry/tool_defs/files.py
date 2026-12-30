"""Reading, writing and handing over files."""
from server.orchestrator import tool_gates
from server.registry.tool import Offer, Outside, Tool, Traits

# File tools. READS and WRITES now have different gates (spec 2026-08-24):
#
#   reads (read_file/list_dir/search_files) are offered when default-read is ON
#     (default) OR a workspace is set — so a novice can "look at my desktop" the
#     moment they install, bounded to the green ring (~/Desktop, ~/Documents,
#     ~/Downloads) plus any workspace. macOS does NOT gate those folders for this
#     app class (measured), so the boundary is our resolver, not the OS.
#   writes (write_file/edit_file) stay workspace-only and session-gated — the
#     green ring is READ-open, not write-open. No workspace ⇒ no writers offered,
#     unchanged from P1.


def _readable(offer: Offer) -> bool:
    return offer.default_read or offer.workspace


def _search_kind(args: dict | None, result: dict | None) -> Outside:
    """By name alone it says the user's own file names and nothing from inside a file, as list_dir does. With a text to
    find, or where the call isn't known, it is what stands in the files; so is a result that shows lines of them."""
    by_name = args is not None and not str(args.get("query") or "").strip() and "matches" not in (result or {})
    return "brought" if by_name else "read"


def _edit_kind(args: dict | None, result: dict | None) -> Outside:
    """Where it didn't find its text, it shows lines of the file (`there_now`)."""
    return "read" if "there_now" in (result or {}) else "brought"


FILES = (
    Tool("read_file",
         "Read a text file, image, PDF, Word, Excel or PowerPoint file: an absolute or ~/ path in Desktop, Documents, "
         "Downloads, or workspace. A long one comes in parts (`pages_read`); page with offset and limit (in lines). "
         "Saved tool outputs are read this way too.",
         {"type": "object", "properties": {
             "path": {"type": "string", "minLength": 1,
                      "description": "File path within the approved readable roots or workspace."},
             "offset": {"type": "integer", "minimum": 0,
                        "description": "Lines to skip from the start (for paging a long file)."},
             "limit": {"type": "integer", "minimum": 1, "description": "Maximum lines to return."}},
             "required": ["path"], "additionalProperties": False},
         offered=_readable, gate=tool_gates.file_arguments_then_app_data,
         traits=Traits(effect="read", parallel=True, outside="read", saves=False)),
    Tool("list_dir",
         "List one level of a folder; with no path, the folders you can "
         "see. Absolute or ~/ path in "
         "Desktop, Documents, Downloads, or the workspace.",
         {
             "type": "object",
             "properties": {"path": {"type": "string", "description": (
                 "Absolute or ~/ folder path in Desktop, Documents, Downloads or the workspace; leave it out to list "
                 "the folders you can see.")}},
             "additionalProperties": False,
         },
         offered=_readable, gate=tool_gates.app_data,           # SBX-5b: another app's private data asks

         traits=Traits(effect="read", parallel=True, outside="brought", saves=False)),
    Tool("search_files",
         "Find files by name (`glob` alone: in every folder you can read) or by a literal string inside (`query`: in "
         "the working folder); `path` looks there instead. complete=false: no match is not absence, see note.",
         {
             "type": "object",
             "properties": {
                 "query": {"type": "string", "description": "Text inside files, not a name."},
                 "path": {"type": "string", "description": "Absolute, ~/ or relative."},
                 "glob": {"type": "string", "description": "Part of a name, or a pattern (*.py)."}},
             "additionalProperties": False,
         },
         offered=_readable,
         traits=Traits(effect="read", parallel=True, outside=_search_kind, saves=False)),
    # Writers stay workspace-only and gated by the session grant (P1b) —
    # except Arslan's own folder, which needs no grant (0.1.48). The text
    # says which, because "you will be asked" made models hedge or refuse.
    Tool("write_file",
         lambda offer: ("Create or overwrite a WORKSPACE file (absolute, ~/ or relative path). "
                        "Missing folders are created. Read an existing file to its end first, as it "
                        "is now (commands, `sed -i` or `>`, aren't checked). "
                        "Not Desktop/Documents. " + (
                            "The workspace is your own folder: saving there needs no "
                            "permission — just write the file." if offer.own_folder else
                            "Depending on the mode, the user may be asked first.")),
         {"type": "object", "properties": {
             "path": {"type": "string", "minLength": 1,
                      "description": "File path in the workspace."},
             "content": {"type": "string", "description": "Complete UTF-8 text to write."}},
             "required": ["path", "content"], "additionalProperties": False},
         offered=lambda offer: offer.workspace, gate=tool_gates.file_arguments_then_write,
         traits=Traits(effect="local_write", parallel=False, outside="brought", saves=True)),
    Tool("edit_file",
         "Replace a UNIQUE occurrence of `old_string` with `new_string` in a "
         "WORKSPACE file (absolute, ~/ or relative path). Read the file first.",
         {
             "type": "object",
             "properties": {
                 "path": {"type": "string", "minLength": 1, "description": "File path in the workspace."},
                 "old_string": {"type": "string", "minLength": 1,
                                "description": "The exact text to replace; it must appear exactly once in the file."},
                 "new_string": {"type": "string", "description": "The text to put in its place."},
             },
             "required": ["path", "old_string", "new_string"],
             "additionalProperties": False,
         },
         offered=lambda offer: offer.workspace, gate=tool_gates.workspace_write,
         traits=Traits(effect="local_write", parallel=False, outside=_edit_kind, saves=True)),
    # Spec 8.9. Where run_command isn't run (the heartbeat: nobody to ask, and not a schedule's own fire), neither is this;
    # a sub-session isn't offered it (`sub_sessions.TOOLS`).
    Tool("move_to_trash",
         "Delete files or folders: moves them to the Mac's Trash. Use it, not rm. Outside the working folder it asks the "
         "user once per call: list all. Up to 200 exact paths, no patterns. Don't delete what it leaves another way.",
         {"type": "object", "properties": {
             "paths": {"type": "array", "items": {"type": "string", "minLength": 1}, "minItems": 1},
             "why": {"type": "string", "description": "One sentence for the user."}},
             "required": ["paths", "why"], "additionalProperties": False},
         offered=lambda offer: offer.workspace and (offer.fire or not offer.nobody_to_ask), gate=tool_gates.trash,
         traits=Traits(effect="local_write", parallel=False, outside="brought", saves=False)),
)

# 0.1.63 D1: a file the user asked for reaches them, not just its Mac path. Offered with the read
# tools, appended after every other built-in so no existing tool moves (the K3 / K7 rule). v0.1.64: resident
# again (arslan.RESIDENT), so the text is kept short for K7's size bar: the size limits and the readable folders
# are left to the executor, whose refusal names each one, and it keeps a title's extension itself.
ATTACH_FILE = Tool("attach_file",
                   "Send an existing file to the user with your answer (a file card on the Mac, the file on their "
                   "iPhone). Use it whenever they ask for a file, a screenshot included, instead of naming its path. "
                   "Save a screenshot you take with a command to a file first, under a new name each time. A picture "
                   "a tool returned that the chat already shows needs no saving: attach_file is for files the user "
                   "wants to take away.",
                   {"type": "object", "properties": {
                       "path": {"type": "string", "minLength": 1,
                                "description": "Absolute, ~/ or workspace-relative."},
                       "title": {"type": "string", "maxLength": 200}},
                       "required": ["path"], "additionalProperties": False},
                   offered=_readable,
                   traits=Traits(effect="local_write", parallel=False, outside="brought", saves=False))
