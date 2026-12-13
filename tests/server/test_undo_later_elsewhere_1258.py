# ruff: noqa: F811 — `ws` is the restore tests' fixture, taken by name
"""#1258 (from #1254 item 5): the undo sheet said a later run that changed the same folders is undone first "from any
conversation", which left the user to guess whose run it was. The checkpoint summary now counts how many of those
later runs ran in another conversation (`later_elsewhere`), so the sheet can say so. Synthetic folders only.
"""
import pytest

from server.services import checkpoints, personal_context
from tests.server.test_s3a_checkpoint_restore import _plenty_of_disk, ws  # noqa: F401 — fixtures
from tests.server.test_undo_own_writes_d1 import _turn

pytestmark = pytest.mark.usefixtures("_plenty_of_disk")


async def _turn_in(conversation_id, run_id, ws, **kw):
    with personal_context.bind(personal_context.TaskMemoryContext(
            task_id=f"t{run_id}", run_id=str(run_id), conversation_id=conversation_id)):
        await _turn(run_id, ws, **kw)


async def test_later_runs_from_another_conversation_are_counted(ws):
    await _turn_in("conv-a", 21, ws, wrote={"a.txt": "by 21"})
    await _turn_in("conv-a", 22, ws, wrote={"a.txt": "by 22"})
    await _turn_in("conv-b", 23, ws, wrote={"a.txt": "by 23"})
    box = checkpoints.summary(21, 0)
    assert box["later"] == [23, 22] and box["later_elsewhere"] == 1


async def test_later_runs_from_this_conversation_only_count_none_elsewhere(ws):
    await _turn_in("conv-a", 31, ws, wrote={"a.txt": "by 31"})
    await _turn_in("conv-a", 32, ws, wrote={"a.txt": "by 32"})
    box = checkpoints.summary(31, 0)
    assert box["later"] == [32] and box["later_elsewhere"] == 0


async def test_a_run_whose_conversation_isnt_known_counts_as_elsewhere(ws):
    # #1317 review P3: two runs with no conversation recorded (a scheduled task, a run before the context was set) are
    # not known to share one, so the sheet doesn't imply they do.
    await _turn(41, ws, wrote={"a.txt": "by 41"})
    await _turn(42, ws, wrote={"a.txt": "by 42"})
    box = checkpoints.summary(41, 0)
    assert box["later"] == [42] and box["later_elsewhere"] == 1
