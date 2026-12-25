"""v0.1.69: `whose_words` says which words of a stored message are the user's. This walks the server's source for the
places that name a message's text (`content`, `display_content`) and pick the user's role in one of the spellings of
`_asks_for_the_users_role`, or that cut the files' lines off a message, and fails on one that neither names the function
nor is listed here with the reason it takes no words of theirs from it. A name that is gone fails too. It reads names, not
what the code does: another spelling, or a text handed on to another module, it does not see."""
import ast
from pathlib import Path

SERVER = Path(__file__).parents[2] / "server"
#: The function's own names, and the cuts it is made from.
ONE = {"spans", "part", "words", "pastes"}
CUTS = {"typed_text", "split_files", "words_key"}

SHOWS = "shows it to the user, or counts it"
GIVES = "gives it to a model as the message it is"
SAME = "looks for the same words again, whoever wrote them"
FILES = "takes its files' lines, not its words"
NOTES = "the notes: all he sent but its files' lines, however it came in"
ELSEWHERE = {
    "api/conversations.py conversation_list": SHOWS,
    "api/desktop.py _under_commanders": SHOWS,
    "api/permissions.py _titles": SHOWS,
    "api/phone.py _phone_message": SHOWS,
    "api/phone.py sub_trees": SHOWS,
    "api/projects.py conversations": SHOWS,
    "orchestrator/arslan.py typed_text": "the cut itself, which the function reads",
    "orchestrator/arslan.py background_body": "a job's goal: its title, and its files' lines",
    "orchestrator/memory.py _natives": FILES,
    "orchestrator/memory.py _replayed": GIVES,
    "orchestrator/memory.py add_message": "stores it",
    "orchestrator/memory.py assemble_working_context": GIVES,
    "orchestrator/memory.py maybe_compact": GIVES,
    "services/conversation_search.py search": GIVES,
    "services/memory_import.py _this_turns_message": NOTES,
    "services/memory_repository.py _own": NOTES,
    "services/memory_repository.py _said_at": NOTES,
    "services/phone_reads.py describe": SHOWS,
    "services/progress.py _titles": GIVES,
    "services/progress_page.py _first_words": SHOWS,
    "services/run_redact.py _erase_told": SAME,
    "services/skill_forge.py _conversation_read_outside": "looks for the marks Arslan put in it",
    "services/task_service.py _asked_in": FILES,
    "services/task_service.py resume_turn": "the task's own instruction again, and its files' lines",
    "services/titler.py _with_pictures": FILES,
    "services/turn_facts.py _to_read": NOTES,
    "services/turn_facts.py extract": NOTES,
    "services/turn_facts.py own_words": SAME,
    "services/turn_facts.py _around_the_deletes": SAME,
    "services/turn_failures.py _ended": SAME,
    "services/turn_undo.py _keep_digests": SAME,
    "ws/arslan.py _files_apart": FILES,
    "ws/arslan.py _history": SHOWS,
    "ws/arslan.py _pasted": SHOWS,
}


def _names(node) -> set[str]:
    return {part.id if isinstance(part, ast.Name) else part.attr for part in ast.walk(node)
            if isinstance(part, (ast.Name, ast.Attribute))}


def _asks_for_the_users_role(node) -> bool:
    """`role == "user"`, `role != "arslan"`, `role in ("user", ...)`, `role.in_(["user", ...])`, `filter_by(role="user")`."""
    for part in ast.walk(node):
        said = {one.value for one in ast.walk(part) if isinstance(one, ast.Constant)} if isinstance(
            part, (ast.Compare, ast.Call)) else ()
        if isinstance(part, ast.Compare) and "role" in _names(part) and (
                "user" in said or ("arslan" in said and isinstance(part.ops[0], (ast.NotEq, ast.NotIn)))):
            return True
        if isinstance(part, ast.Call) and isinstance(part.func, ast.Attribute) and "user" in said and (
                (part.func.attr == "in_" and "role" in _names(part.func))
                or (part.func.attr == "filter_by" and any(word.arg == "role" for word in part.keywords))):
            return True
    return False


def _goes_through_it(node) -> bool:
    return any(isinstance(part, ast.Attribute) and part.attr in ONE and isinstance(part.value, ast.Name)
               and part.value.id == "whose_words" for part in ast.walk(node))


def places(source: str) -> dict[str, bool]:
    """Each function or method (and other statement of a module) that could take a message as the user's words, and
    whether it goes through the function, itself or by one of its own module that does."""
    parts = [part for node in ast.parse(source).body
             for part in (node.body if isinstance(node, ast.ClassDef) else [node])]
    texts = {"content", "display_content"} | {target.id for part in parts if isinstance(part, ast.Assign) and "content" in _names(part.value)
                           for target in part.targets if isinstance(target, ast.Name)}
    through = {part.name for part in parts if hasattr(part, "name") and _goes_through_it(part)}
    return {getattr(part, "name", f"line {part.lineno}"): _goes_through_it(part) or bool(names & through)
            for part in parts if (names := _names(part)) & CUTS
            or (names & texts and _asks_for_the_users_role(part))}


def test_the_walk_sees_a_second_reading():
    second = "async def reads(db):\n    return await db.scalar(select(M.content).where(M.role == 'user'))\n"
    assert places(second) == {"reads": False}
    assert places("def reads(text):\n    return typed_text(text)\n") == {"reads": False}
    assert places("ROW = (M.content, M.id)\n" + second.replace("M.content", "*ROW")) == {"reads": False}
    for spelled in ("M.role != 'arslan'", "'user' == M.role", "M.role.in_(['user'])", "M.role in ('user', 'phone')"):
        assert places(second.replace("M.role == 'user'", spelled)) == {"reads": False}, spelled
    assert places("def reads(q):\n    return [m.content for m in q.filter_by(role='user')]\n") == {"reads": False}
    assert places(second.replace("M.content", "M.display_content")) == {"reads": False}
    assert places(second.replace("M.role == 'user'", "M.role == 'arslan'")) == {}
    one = "def one(row):\n    return whose_words.words(typed_text(row))\n"
    assert places(one + "def reads(row):\n    return one(row), typed_text(row)\n") == {"one": True, "reads": True}


def test_every_place_that_takes_a_message_as_his_words_goes_through_the_one_function():
    seen = {}
    for path in sorted(SERVER.rglob("*.py")):
        if "migrations" not in path.parts and path.name != "whose_words.py":
            seen |= {f"{path.relative_to(SERVER)} {name}": through
                     for name, through in places(path.read_text(encoding="utf-8")).items()}
    beside = {name for name, through in seen.items() if not through}
    assert beside == set(ELSEWHERE), sorted(beside ^ set(ELSEWHERE))
    assert {"services/net_policy.py _named", "services/project_evidence.py check_said"} <= {
        name for name, through in seen.items() if through}
