# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""
Completeness tests for DomainRegistry.

The registry is the project's recommended routing layer (python/README.md,
"Domain Router via registry.py"). A tool defined in tools/domains but missing
from every domain_map list is invisible to route_intent()/get_domain()
consumers even though the MCP server exposes it. These tests keep the router
in sync with the domain modules so such drift fails CI instead of shipping.
"""

import importlib
import pkgutil

from langchain_core.tools import BaseTool

import tools.domains
from tools.registry import DomainRegistry


def _domain_tools():
    """Every langchain tool defined in tools/domains/*.py as (module, tool) pairs."""
    found = []
    for module_info in pkgutil.iter_modules(tools.domains.__path__):
        module = importlib.import_module(f"tools.domains.{module_info.name}")
        for attr_name in dir(module):
            attr = getattr(module, attr_name)
            if isinstance(attr, BaseTool):
                found.append((module_info.name, attr))
    return found


# ── Drift guard: router must cover every domain tool ─────────────────

def test_every_domain_tool_is_registered_in_the_router():
    registry = DomainRegistry()
    registered = {t.name for tools in registry.domain_map.values() for t in tools}
    missing = sorted(
        {f"{module}.{tool.name}" for module, tool in _domain_tools() if tool.name not in registered}
    )
    assert not missing, (
        f"Tools defined in tools/domains but missing from the registry domain_map "
        f"(add them to the matching domain list in tools/registry.py): {missing}"
    )


def test_domain_map_holds_no_unknown_tools():
    # Every registry entry must be a langchain tool so route_intent consumers
    # can rely on .name being present.
    registry = DomainRegistry()
    for domain, domain_tools in registry.domain_map.items():
        for tool in domain_tools:
            assert isinstance(tool, BaseTool), (
                f"Domain '{domain}' lists a non-tool entry: {tool!r}"
            )


# ── Regression: previously missing write/read tools route correctly ──

def test_route_intent_delete_loan():
    registry = DomainRegistry()
    tools = registry.route_intent("Delete loan application 5")
    tool_names = [t.name for t in tools]
    assert "delete_loan" in tool_names, (
        f"Expected delete_loan for a delete-loan intent, got {tool_names}"
    )


def test_route_intent_update_loan():
    registry = DomainRegistry()
    tools = registry.route_intent("Update the loan application details")
    tool_names = [t.name for t in tools]
    assert "update_loan" in tool_names, (
        f"Expected update_loan for an update-loan intent, got {tool_names}"
    )


def test_route_intent_loan_history():
    registry = DomainRegistry()
    tools = registry.route_intent("Show the loan repayment history")
    tool_names = [t.name for t in tools]
    assert "get_loan_history" in tool_names, (
        f"Expected get_loan_history for a loan-history intent, got {tool_names}"
    )


def test_route_intent_update_client():
    registry = DomainRegistry()
    tools = registry.route_intent("Update this client's details")
    tool_names = [t.name for t in tools]
    assert "update_client" in tool_names, (
        f"Expected update_client for an update-client intent, got {tool_names}"
    )


def test_route_intent_delete_client():
    registry = DomainRegistry()
    tools = registry.route_intent("Delete this client's profile")
    tool_names = [t.name for t in tools]
    assert "delete_client" in tool_names, (
        f"Expected delete_client for a delete-client intent, got {tool_names}"
    )


def test_route_intent_get_group():
    registry = DomainRegistry()
    tools = registry.route_intent("Show me details for the group")
    tool_names = [t.name for t in tools]
    assert "get_group" in tool_names, (
        f"Expected get_group for a group-details intent, got {tool_names}"
    )


def test_route_intent_create_group():
    registry = DomainRegistry()
    tools = registry.route_intent("Create a new lending group")
    tool_names = [t.name for t in tools]
    assert "create_pending_group" in tool_names, (
        f"Expected create_pending_group for a create-group intent, got {tool_names}"
    )


def test_route_intent_create_group_exposes_both_contracts():
    # 'clients' and 'groups' both define a create_group domain function with
    # opposite semantics (active with members vs pending with external_id).
    # A query touching both domains must surface both contracts under
    # distinct router identities, never a name collision.
    registry = DomainRegistry()
    tools = registry.route_intent("Create a group for these clients")
    tool_names = [t.name for t in tools]
    assert {"create_active_group", "create_pending_group"} <= set(tool_names), (
        f"Expected both group-creation contracts, got {tool_names}"
    )


def test_router_tool_names_are_unique_across_domains():
    # route_intent()/get_all_tools() de-duplicate by tool name, so two
    # registered tools sharing a name would silently drop one of them.
    registry = DomainRegistry()
    owner = {}
    for domain, domain_tools in registry.domain_map.items():
        for tool in domain_tools:
            assert tool.name not in owner, (
                f"Tool name '{tool.name}' is registered in both "
                f"'{owner[tool.name]}' and '{domain}'; router identities "
                f"must be unique."
            )
            owner[tool.name] = domain


# ── Aggregated tool list must carry the same coverage ────────────────

def test_get_all_tools_covers_all_domain_tools():
    registry = DomainRegistry()
    all_names = {t.name for t in registry.get_all_tools()}
    missing = sorted({tool.name for _, tool in _domain_tools() if tool.name not in all_names})
    assert not missing, (
        f"get_all_tools() is missing tools defined in tools/domains: {missing}"
    )
