"""v0.1.65: a request to add an MCP server finds the capability flow (Mac run 789, 2026-11-28).

Asked to add an MCP server by name, the agent searched its tools with find_tools, got an installed server's own
`add_*` tools back instead of find_capability, raised no install card, and offered to edit Arslan's own database by
hand. find_capability's text now names that request, and propose_capability's says never to add one another way.
Stand-in MCP tools only; no network.
"""
import sys

import pytest

from server.orchestrator import arslan, on_demand, tool_loop
from server.registry import hands_tools
from server.services import agent_browser, task_service

#: The run's first query, and others a model could write for the same request.
QUERIES = ("MCP server add install register", "install mcp server", "add an MCP server", "connect a plugin")
#: Stand-ins for an installed knowledge-graph server's tools, which outranked find_capability in run 789.
SERVER_TOOLS = [{"key": f"mcp_5__{name}", "description": about, "parameters": {"type": "object", "properties": {}}}
                for name, about in (
                    ("add_observations", "Add new observations to existing entities in the knowledge graph"),
                    ("create_entities", "Create multiple new entities in the knowledge graph"),
                    ("create_relations", "Create multiple new relations between entities in the knowledge graph"),
                    ("delete_entities", "Delete multiple entities and their associated relations"),
                    ("read_graph", "Read the entire knowledge graph"),
                    ("search_nodes", "Search for nodes in the knowledge graph based on a query"))]


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(agent_browser, "available", lambda: True)
    monkeypatch.setattr(hands_tools, "desktop_available", lambda: True)
    monkeypatch.setattr(task_service, "current", lambda: object())


@pytest.mark.parametrize("query", QUERIES)
async def test_an_install_request_finds_find_capability_first(execution_db, mac, query):
    shown = {t["key"] for t in await arslan._arslan_tools()}
    candidates = [t for t in await arslan._every_tool() if t["key"] not in shown] + SERVER_TOOLS
    found = on_demand.find(query, candidates, tool_loop._tool_params)
    assert found["tools"][0]["name"] == "find_capability", [t["name"] for t in found["tools"]]


async def test_installing_a_skill_lists_find_capability_beside_create_skill(execution_db, mac):
    """"Install a skill" may mean writing one (create_skill, first by its name) or adding one (find_capability):
    both are offered."""
    shown = {t["key"] for t in await arslan._arslan_tools()}
    candidates = [t for t in await arslan._every_tool() if t["key"] not in shown] + SERVER_TOOLS
    names = [t["name"] for t in on_demand.find("install a skill", candidates, tool_loop._tool_params)["tools"]]
    assert names[:2] == ["create_skill", "find_capability"], names


async def test_what_find_tools_shows_names_the_install_case(execution_db, mac):
    """#1016 review: find_tools shows a built-in tool by its first sentence and its parameters only, so the install
    case has to be there, not later in the description (the whole text reaches the model only the next turn)."""
    shown = {t["key"] for t in await arslan._arslan_tools()}
    candidates = [t for t in await arslan._every_tool() if t["key"] not in shown] + SERVER_TOOLS
    entry = next(t for t in on_demand.find(QUERIES[0], candidates, tool_loop._tool_params)["tools"]
                 if t["name"] == "find_capability")
    assert "the user asks you to add, install or connect one" in entry["about"], entry["about"]
    assert "What the user asked to add" in entry["parameters"]["properties"]["need"]["description"]


async def test_every_find_capability_result_says_never_by_arslans_own_store(monkeypatch):
    """The "never another way" line rides on every find_capability result, which the model reads in this turn."""
    from server.registry import executors
    from server.services import capability_search
    monkeypatch.setattr(capability_search, "search", _no_candidates)
    monkeypatch.setattr(capability_search, "remember", lambda *a, **k: None)
    monkeypatch.setattr(capability_search, "for_model", lambda result: {"candidates": []})
    out = await executors.FindCapabilityExecutor().execute({"need": "zz-server", "keywords": ["mcp"]})
    assert "never by reading or editing Arslan's own settings, files or database" in out["note"]


async def _no_candidates(*args, **kwargs):
    return {}
