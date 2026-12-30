"""Tasks Arslan runs later, once or on a schedule."""
from server.orchestrator import tool_gates
from server.registry.tool import Tool, Traits

# Self-scheduling (P2). Independent of the workspace — a scheduled task
# needs no directory. Creating one is gated by a session grant in the tool
# loop; listing and cancelling are not, because a user must always be able
# to see and undo what was created.
SCHEDULE = (
    Tool("schedule_task",
         # The first sentence is all find_tools shows, and only its first 240 characters: it says what this is for, and where
         # a plain reminder goes (the owner, 2026-12-27). A task that ends while Arslan is in front shows nothing.
         'Schedule a task YOU will do later, once or repeatedly ("at three, check X and tell me"), its result on the '
         "Scheduled page; NOT to remind the user: a plain reminder or alarm goes in the Reminders app (mac_applescript). "
         "Asked by name for a task of yours, use this. The user is asked for permission: for this "
         # S1 (U14 d); ASK1-b (v0.1.64): commands that need no OK, in the sandbox.
         "task, or any task for the rest of the conversation. A run is "
         "unattended: it writes files only in Arslan's own folder, runs only "
         "commands that need no OK, inside the sandbox (offline when this turn read "
         "outside content), only calls MCP tools the server marks read-only, and any step that "
         # INB5: the Inbox is gone; what a run could not do is listed under its task (#605 review F3).
         "needs an OK is refused and listed under the task on their Scheduled page.",
         {
             "type": "object",
             "properties": {
                 "name": {"type": "string", "minLength": 1, "maxLength": 80, "description": (
                     "Says by itself what it is about: 'Check the ticket price'. Shows on a locked screen: no password, code "
                     "or account number.")},
                 "prompt": {"type": "string", "minLength": 1, "description": "What to do when it runs."},
                 "when": {"type": "string", "minLength": 1, "description": (
                     "Once: 'at: 2026-12-31 15:30' (this Mac's time) or 'in: 1200' (seconds from now). Repeated: "
                     "'every: 3600' (seconds, at least 900) or 'cron: 0 9 * * *'.")},
             },
             "required": ["name", "prompt", "when"],
             "additionalProperties": False,
         },
         gate=tool_gates.schedule,
         traits=Traits(effect="external_write", parallel=False, outside="brought", saves=False)),
    Tool("list_my_tasks",
         "List the scheduled tasks, with their ids and schedules.",
         {"type": "object", "properties": {}, "additionalProperties": False},
         traits=Traits(effect="read", parallel=True, outside="brought", saves=False)),
    Tool("cancel_task",
         "Delete a scheduled task. args: {task_id}.",
         {
             "type": "object",
             # No "type": a number and the string "3" are both accepted (⓪Plan's Q9: no type arrays).
             "properties": {"task_id": {"description": "The task id from list_my_tasks (a number, e.g. 3)."}},
             "required": ["task_id"],
             "additionalProperties": False,
         },
         traits=Traits(effect="external_write", parallel=False, outside="brought", saves=False)),
)
