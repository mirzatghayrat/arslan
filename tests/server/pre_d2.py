"""v0.1.66-beta.4 (the user's decision D2, as in Claude Code): leaving the sandbox is per call. The outside card no longer
offers "In this conversation", and a conversation grant to run commands outside the sandbox stored before is ignored
where it is read (`permissions._ONCE_ONLY` holds "outside").

The path such a grant took through the command gate (`by_grant`: read again at execute, the click-lift rule under it,
its ledger row written after the executor) is still in the code, unreachable. Tests that use a stored grant as their way
to run a command outside the sandbox turn the old reading back on with this, so that path stays tested until it is
removed; tests of what D2 changed read the grant as the product does now. That path, this helper and the tests that
use it are removed in 0.1.67 with the follow-up PR (the condition: the stored grants stay retired,
`permission_store.RETIRED_KINDS`, so nothing can reach `by_grant` any more)."""


def outside_grants_read_as_before_d2(monkeypatch) -> None:
    from server.services import permission_store, permissions
    monkeypatch.setattr(permissions, "_ONCE_ONLY", permissions._ONCE_ONLY - {"outside"})
    monkeypatch.setattr(permission_store, "RETIRED_KINDS", frozenset())
    monkeypatch.setattr(permissions, "_ALWAYS_ASKS", frozenset({"outside"}))
