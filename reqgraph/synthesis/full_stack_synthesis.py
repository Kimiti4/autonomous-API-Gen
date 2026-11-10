"""Derive frontend routes and service bindings from synthesized APIs (CP060)."""
from __future__ import annotations

import re

from isr.core.graph import Edge, EdgeType, ISRGraph, Node, NodeType
from reqgraph.core.graph import RequirementGraph
from reqgraph.synthesis.contract import ElementProvenance, TraceLink
from reqgraph.synthesis.obligation_preservation import ensure_fail_closed_api_security

_ROUTE_SLUG = re.compile(r"[^a-z0-9]+")


def derive_full_stack_surface(
    *,
    system_id: str,
    requirements: RequirementGraph,
    nodes: dict[str, Node],
    edges: dict[str, Edge],
    trace: list[TraceLink],
) -> tuple[dict[str, Node], dict[str, Edge]]:
    """Attach application service, EXPOSES, frontend routes, and UI interactions."""
    api_nodes = [n for n in nodes.values() if n.type is NodeType.API]
    if not api_nodes:
        return nodes, edges

    slug = _slug_from_system_id(system_id)
    service_id = f"service:synthesis:{slug}"
    aggregate_data_id = f"data:synthesis:{slug}"
    title = slug.replace("-", " ").title()
    if aggregate_data_id not in nodes:
        nodes[aggregate_data_id] = Node(
            id=aggregate_data_id,
            type=NodeType.DATA_MODEL,
            properties={
                "label": title.replace(" ", ""),
                "behavior": {
                    "fields": [
                        {"name": "id", "value_type": "identifier"},
                        {"name": "status", "value_type": "string"},
                    ],
                },
                "provenance": ElementProvenance.ENGINEERING_DERIVED.value,
                "engineering_rationale": "synthesis-aggregate-persistence",
            },
        )
        trace.append(
            TraceLink(f"synthesis:{slug}", aggregate_data_id, ElementProvenance.ENGINEERING_DERIVED)
        )
    if service_id not in nodes:
        nodes[service_id] = Node(
            id=service_id,
            type=NodeType.SERVICE,
            properties={
                "label": f"{slug} application",
                "behavior": {"rules": [], "transitions": []},
                "provenance": ElementProvenance.ENGINEERING_DERIVED.value,
                "engineering_rationale": "synthesis-application-boundary",
            },
        )
        trace.append(
            TraceLink(
                f"synthesis:{slug}",
                service_id,
                ElementProvenance.ENGINEERING_DERIVED,
            )
        )
    persist_id = f"persist:{service_id}:{aggregate_data_id}"
    if persist_id not in edges:
        edges[persist_id] = Edge(
            id=persist_id,
            type=EdgeType.PERSISTS,
            source_id=service_id,
            target_id=aggregate_data_id,
        )

    entity_label = str(nodes[aggregate_data_id].properties.get("label") or "Resource")

    for api in sorted(api_nodes, key=lambda n: n.id):
        _link_api_to_service(api, service_id, nodes, edges, trace)
        _link_api_security(api, nodes, edges, trace, entity_label)

    route_id = f"frontend:{slug}"
    requires_auth = any(n.type is NodeType.SECURITY_POLICY for n in nodes.values())
    if route_id not in nodes:
        nodes[route_id] = Node(
            id=route_id,
            type=NodeType.FRONTEND_ROUTE,
            properties={
                "label": title,
                "behavior": {
                    "path": f"/{slug}",
                    "title": title,
                    "requires_auth": requires_auth,
                },
                "provenance": ElementProvenance.ENGINEERING_DERIVED.value,
                "engineering_rationale": "synthesis-primary-workflow-route",
            },
        )
        trace.append(
            TraceLink(
                f"synthesis:{slug}",
                route_id,
                ElementProvenance.ENGINEERING_DERIVED,
            )
        )

    primary_api = next(
        (
            api
            for api in sorted(api_nodes, key=lambda n: n.id)
            if str((api.properties.get("behavior") or {}).get("method") or "")
            in {"POST", "PUT", "PATCH"}
        ),
        sorted(api_nodes, key=lambda n: n.id)[0],
    )
    for api in api_nodes:
        edge_id = f"routes-to:{route_id}:{api.id}"
        if edge_id not in edges:
            edges[edge_id] = Edge(
                id=edge_id,
                type=EdgeType.ROUTES_TO,
                source_id=route_id,
                target_id=api.id,
            )
            trace.append(
                TraceLink(route_id, api.id, ElementProvenance.ENGINEERING_DERIVED)
            )

    interaction_id = f"interaction:{slug}:primary"
    if interaction_id not in nodes:
        nodes[interaction_id] = Node(
            id=interaction_id,
            type=NodeType.FRONTEND_INTERACTION,
            properties={
                "label": f"Submit {title}",
                "behavior": {
                    "label": "Submit",
                    "action": "submit",
                    "success_message": "Completed",
                },
                "provenance": ElementProvenance.ENGINEERING_DERIVED.value,
                "engineering_rationale": f"primary-operation:{primary_api.id}",
            },
        )
        trace.append(
            TraceLink(route_id, interaction_id, ElementProvenance.ENGINEERING_DERIVED)
        )

    contain_id = f"contains:{route_id}:{interaction_id}"
    invoke_id = f"invokes:{interaction_id}:{primary_api.id}"
    if contain_id not in edges:
        edges[contain_id] = Edge(
            id=contain_id,
            type=EdgeType.CONTAINS,
            source_id=route_id,
            target_id=interaction_id,
        )
    if invoke_id not in edges:
        edges[invoke_id] = Edge(
            id=invoke_id,
            type=EdgeType.INVOKES,
            source_id=interaction_id,
            target_id=primary_api.id,
        )

    return nodes, edges


def _slug_from_system_id(system_id: str) -> str:
    raw = system_id.removeprefix("synthesis-")
    slug = _ROUTE_SLUG.sub("-", raw.lower()).strip("-")
    return slug or "application"


def _link_api_to_service(
    api: Node,
    service_id: str,
    nodes: dict[str, Node],
    edges: dict[str, Edge],
    trace: list[TraceLink],
) -> None:
    edge_id = f"exposes:{service_id}:{api.id}"
    if edge_id not in edges:
        edges[edge_id] = Edge(
            id=edge_id,
            type=EdgeType.EXPOSES,
            source_id=service_id,
            target_id=api.id,
        )
        trace.append(TraceLink(service_id, api.id, ElementProvenance.ENGINEERING_DERIVED))


def _security_for_api(api: Node, nodes: dict[str, Node]) -> str | None:
    operation_id = str((api.properties.get("behavior") or {}).get("operation_id") or "")
    explicit_matches = [
        node.id
        for node in nodes.values()
        if node.type is NodeType.SECURITY_POLICY
        and node.properties.get("source_requirement_ids")
        and any(
            operation_id in (rule.get("actions") or ())
            for rule in ((node.properties.get("behavior") or {}).get("rules") or ())
            if isinstance(rule, dict)
        )
    ]
    if len(explicit_matches) == 1:
        return explicit_matches[0]
    if len(explicit_matches) > 1:
        raise ValueError(
            f"synthesis-ambiguous-explicit-security-binding:{api.id}:{operation_id}"
        )
    req_ids = api.properties.get("source_requirement_ids") or []
    for req_id in req_ids:
        candidate = f"security:{req_id}"
        if candidate in nodes:
            return candidate
    suffix = api.id.removeprefix("api:")
    legacy = f"security:{suffix}"
    if legacy in nodes:
        return legacy
    return None


def _link_api_security(
    api: Node,
    nodes: dict[str, Node],
    edges: dict[str, Edge],
    trace: list[TraceLink],
    entity_label: str,
) -> None:
    sec_id = _security_for_api(api, nodes)
    if sec_id is None:
        sec_id = ensure_fail_closed_api_security(
            api=api, nodes=nodes, entity_label=entity_label
        )
        if not sec_id:
            return
        trace.append(
            TraceLink(api.id, sec_id, ElementProvenance.ENGINEERING_DERIVED)
        )
    sec = nodes[sec_id]
    sec_props = dict(sec.properties)
    sec_behavior = dict(sec_props.get("behavior") or {})
    # Policies derive resource and predicate semantics from their
    # authorization obligation.  Only source-bound policies retain those
    # semantics through the canonical obligation; default fail-closed
    # policies may carry an aggregate entity label without losing origin.
    is_source_bound = bool(sec_props.get("source_requirement_ids"))
    if not is_source_bound and sec_props.get("engineering_rationale") == "default-fail-closed-authenticated":
        rules = []
        for rule in sec_behavior.get("rules") or []:
            rule = dict(rule)
            rule["resource"] = entity_label
            rules.append(rule)
        if rules:
            sec_behavior["rules"] = rules
    sec_props["behavior"] = sec_behavior
    nodes[sec_id] = Node(id=sec.id, type=sec.type, properties=sec_props)
    props = dict(api.properties)
    behavior = dict(props.get("behavior") or {})
    policy_ids = list(behavior.get("authorization_policy_ids") or [])
    if sec_id not in policy_ids:
        policy_ids.append(sec_id)
    # Merge the matched security policy's source requirements into the API.
    # A functional API may legitimately carry both a functional requirement
    # (its business operation) and a security requirement (the authorization
    # contract the explicit policy supplies).  Without this merge, the B-03
    # verifier reports a false positive on every cross-purpose binding such as
    # order.submit hosted by one functional requirement but authored under a
    # different security requirement.
    existing_api_sources = set(props.get("source_requirement_ids") or [])
    policy_sources = set(sec_props.get("source_requirement_ids") or [])
    merged_sources = sorted(existing_api_sources | policy_sources)
    props["source_requirement_ids"] = merged_sources
    behavior["authorization_policy_ids"] = policy_ids
    props["behavior"] = behavior
    nodes[api.id] = Node(id=api.id, type=api.type, properties=props)

    edge_id = f"secured-by:{api.id}:{sec_id}"
    if edge_id not in edges:
        edges[edge_id] = Edge(
            id=edge_id,
            type=EdgeType.SECURED_BY,
            source_id=api.id,
            target_id=sec_id,
        )
        trace.append(TraceLink(api.id, sec_id, ElementProvenance.ENGINEERING_DERIVED))


def assert_has_compilable_frontend(graph: ISRGraph) -> None:
    """Raise when APIs exist but no frontend route was derived."""
    apis = [n for n in graph.nodes.values() if n.type is NodeType.API]
    routes = [n for n in graph.nodes.values() if n.type is NodeType.FRONTEND_ROUTE]
    if apis and not routes:
        raise ValueError("synthesis-frontend-route-missing")
