"""The goal and job texts name only what exists: no button that went with its window, no `/goal` word the parser
doesn't know, in any language."""
import re
from pathlib import Path

import pytest

from server.services import goal_command, runtime_messages, task_validation
from server.services.goal_mode import GoalCheck, GoalSpec

WEB = Path(__file__).resolve().parents[2] / "web/src/locales"
#: The "Accept result" button and the "Task status" window, as the texts named them.
GONE = ("accept result", "接受结果", "結果を承認", "acepta el resultado", "ergebnis annehmen", "accepter le résultat",
        "task status", "任务状态", "タスクの状態", "estado de la tarea", "aufgabenstatus", "état de la tâche")
VERBS = {"status", "start", "resume", "note", "clear", "pause", "edit", "from"}
#: Words of a sentence that only mentions `/goal`.
PROSE = {"and", "followed", "command", "y", "seguido", "aún", "und", "et", "suivi", "n"}
#: The goal card's Edit button, per language, in the order jobs.ts lists them.
LANGUAGES = ("en", "zh", "ja", "es", "de", "fr")


def _texts():
    for locale, messages in runtime_messages.MESSAGES.items():
        for key, text in messages.items():
            yield f"{locale}.{key}", text
    for name in ("jobs.ts", "proactive.ts"):
        yield name, (WEB / name).read_text(encoding="utf-8").replace('\\"', '"')
    report = {"artifacts": []}
    for locale in LANGUAGES:
        yield f"{locale}.failed_output", task_validation.failure_output("", report, locale)


def test_no_text_names_a_removed_button_or_window():
    found = [(where, name) for where, text in _texts() for name in GONE if name in text.lower()]
    assert not found


def test_every_goal_word_a_text_names_is_one_the_parser_knows():
    named = {(where, word) for where, text in _texts() for word in re.findall(r"/goal ([a-zà-ÿ]+)", text)}
    assert not {(where, word) for where, word in named if word not in VERBS | PROSE}
    source = Path(goal_command.__file__).read_text(encoding="utf-8")
    assert all(f'"{verb}' in source for verb in VERBS)


@pytest.mark.parametrize("key", ["goal_review", "goal_unjudged", "goal_unprotected"])
def test_a_goal_stopped_for_review_names_the_cards_edit_button(key):
    labels = re.findall(r'"edit": "([^"]+)"', (WEB / "jobs.ts").read_text(encoding="utf-8"))
    assert len(labels) == len(LANGUAGES)
    for locale, label in zip(LANGUAGES, labels, strict=True):
        text = runtime_messages.MESSAGES[locale][key]
        assert label in text and "/goal" in text, locale
        assert "/goal edit" not in text, locale        # alone it is refused: it takes the card's form


def test_goal_edit_alone_is_refused():
    spec = GoalSpec(objective="Sum the invoices", tier="standard",
                    checks=(GoalCheck(id="c1", kind="judgement", description="It adds up"),))
    with pytest.raises(ValueError, match="objective:"):
        goal_command.edited_spec(spec, "edit")
