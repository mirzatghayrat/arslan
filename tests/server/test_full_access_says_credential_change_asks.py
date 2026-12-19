"""What Full access asks about credential files: only changing them (`protected-write`), never plainly reading them.
`self_status.APPROVALS` is what the model is told, so it must not read as covering reads."""
from server.services import permissions, self_status


def test_the_only_credential_ask_is_a_write():
    assert "protected-write" in permissions._FULL_ACCESS_ASKS
    assert not any("read" in rule for rule in permissions._FULL_ACCESS_ASKS)


def test_the_full_access_status_line_says_a_servers_deleting_tools_ask():
    assert "destructive" not in permissions._FULL_ACCESS_KINDS and "mcp_tool" in permissions._FULL_ACCESS_KINDS
    assert "may delete or change things, one that says nothing about itself too, ask once per server per conversation" \
        in self_status.APPROVALS["full_access"]


def test_the_full_access_status_line_names_changing_credential_files():
    line = self_status.APPROVALS["full_access"]
    assert "changing credential files" in line
    assert "AppleScript and Shortcuts, credential files" not in line
