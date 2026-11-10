"""CP067-R6-W07 B-03 obligation replay and fail-closed adversarial cases."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from certification.isr_independent_verification.b03_synthesis_obligation_replay import (
    BOUNDED_WORKLOADS,
    INDEPENDENT_VERIFIER_B03,
    run_b03_synthesis_obligation_replay,
    verify_b03_obligation_preservation,
    write_b03_replay_report,
)
from certification.synthesis.pipeline import synthesize_for_workload
from isr.core.graph import Edge, EdgeType, ISRGraph, Node, NodeType
from isr.core.revision import ISRRevision


def _revision_with(
    revision: ISRRevision,
    *,
    nodes: dict[str, Node] | None = None,
    edges: dict[str, Edge] | None = None,
) -> ISRRevision:
    graph = ISRGraph(
        nodes=nodes if nodes is not None else dict(revision.graph.nodes),
        edges=edges if edges is not None else dict(revision.graph.edges),
    )
    return ISRRevision.create(
        revision.system_id,
        revision.revision_id,
        revision.schema_version,
        graph,
        revision.provenance,
    )


def _payroll():
    return synthesize_for_workload("payroll")


def _orders():
    return synthesize_for_workload("orders")


def _appointments():
    return synthesize_for_workload("appointments")


def test_b03_replay_binds_three_workloads_and_fails_closed_until_candidates_are_repaired():
    report = run_b03_synthesis_obligation_replay()
    assert tuple(row["workload_id"] for row in report["workloads"]) == BOUNDED_WORKLOADS
    assert report["verifier_id"] == INDEPENDENT_VERIFIER_B03
    assert len(report["verifier_code_sha256"]) == 64
    assert report["passed"] is False
    assert report["status"] == "NOT_CERTIFIED"
    assert all(row["source_revision_identity"]["repository_commit"] for row in report["workloads"])
    assert all(row["source_revision_identity"]["source_bundle_digest"] for row in report["workloads"])
    assert all(row["destination_revision_identity"]["content_hash"] for row in report["workloads"])
    assert all(row["plan_digest"] for row in report["workloads"])
    assert all(
        row["source_revision_identity"]["reviewer_verdict_ref_status"]
        == "NOT_PRESENT_IN_WORKLOAD_REGISTRY"
        for row in report["workloads"]
    )
    assert all(row["source_revision_identity"]["reviewer_approval_refs"] for row in report["workloads"])
    rows = {row["workload_id"]: row for row in report["workloads"]}
    assert rows["payroll"]["passed"] is True
    assert rows["orders"]["passed"] is False
    assert rows["appointments"]["passed"] is False
    assert (
        "authorization-policy-source-binding-mismatch:"
        "api:tor-ae6d1ac906206fae:security:tor-6152b9ee2964b6eb"
    ) in rows["orders"]["findings"]
    assert "duplicate-operation-id:order.submit" in rows["orders"]["findings"]
    assert "operation-path-altered:tor-ae6d1ac906206fae" in rows["orders"]["findings"]
    assert (
        "authorization-policy-source-binding-mismatch:"
        "api:tor-3c43c58f4027cb36:security:tor-586c3d8935967536"
    ) in rows["appointments"]["findings"]
    assert "operation-path-altered:tor-4a783ac7f483fc49" in rows["appointments"]["findings"]


def test_orders_resource_and_broadened_grant_fail_with_specific_rule_findings():
    requirements, revision, _ = _orders()
    nodes = dict(revision.graph.nodes)
    policy = nodes["security:tor-6152b9ee2964b6eb"]
    behavior = copy.deepcopy(policy.properties["behavior"])
    for rule in behavior["rules"]:
        rule["resource"] = "Resource"
    behavior["rules"].append(
        {
            "rule_id": "r7d-overbroad-read",
            "effect": "allow",
            "roles": ["order_operator"],
            "actions": ["order.read"],
            "resource": "Resource",
        }
    )
    nodes[policy.id] = Node(
        id=policy.id,
        type=policy.type,
        properties={**policy.properties, "behavior": behavior},
    )
    report = verify_b03_obligation_preservation(
        "orders", requirements, _revision_with(revision, nodes=nodes)
    )
    assert report.passed is False
    assert (
        "security-unexpected-rule:tor-6152b9ee2964b6eb:allow:order.create:Resource"
    ) in report.findings
    assert (
        "security-unexpected-rule:tor-6152b9ee2964b6eb:allow:order.read:Resource"
    ) in report.findings


def test_orders_conflicting_delete_allow_fails_closed():
    requirements, revision, _ = _orders()
    nodes = dict(revision.graph.nodes)
    policy = nodes["security:tor-6152b9ee2964b6eb"]
    behavior = copy.deepcopy(policy.properties["behavior"])
    behavior["rules"].append(
        {
            "rule_id": "r7d-conflicting-delete-allow",
            "effect": "allow",
            "roles": ["order_operator"],
            "actions": ["order.delete"],
            "resource": "Order",
        }
    )
    nodes[policy.id] = Node(
        id=policy.id,
        type=policy.type,
        properties={**policy.properties, "behavior": behavior},
    )
    report = verify_b03_obligation_preservation(
        "orders", requirements, _revision_with(revision, nodes=nodes)
    )
    assert (
        "security-unexpected-rule:tor-6152b9ee2964b6eb:allow:order.delete:Order"
    ) in report.findings


def test_appointments_requires_exact_own_and_other_provider_predicates():
    requirements, revision, _ = _appointments()
    nodes = dict(revision.graph.nodes)
    policy = nodes["security:tor-778b2123eb41ae42"]
    behavior = copy.deepcopy(policy.properties["behavior"])
    for rule in behavior["rules"]:
        rule["conditions"] = {"attribute_conditions": ["unrelated_attribute"]}
    nodes[policy.id] = Node(
        id=policy.id,
        type=policy.type,
        properties={**policy.properties, "behavior": behavior},
    )
    report = verify_b03_obligation_preservation(
        "appointments", requirements, _revision_with(revision, nodes=nodes)
    )
    assert (
        "security-required-rule-missing:tor-778b2123eb41ae42:allow:appointment.read"
    ) in report.findings
    assert (
        "security-required-rule-missing:tor-778b2123eb41ae42:deny:appointment.read"
    ) in report.findings


def test_appointments_duplicate_rule_fails_closed():
    requirements, revision, _ = _appointments()
    nodes = dict(revision.graph.nodes)
    policy = nodes["security:tor-778b2123eb41ae42"]
    behavior = copy.deepcopy(policy.properties["behavior"])
    duplicate = copy.deepcopy(behavior["rules"][0])
    duplicate["rule_id"] = "r7d-duplicate-read"
    behavior["rules"].append(duplicate)
    nodes[policy.id] = Node(
        id=policy.id,
        type=policy.type,
        properties={**policy.properties, "behavior": behavior},
    )
    report = verify_b03_obligation_preservation(
        "appointments", requirements, _revision_with(revision, nodes=nodes)
    )
    assert (
        "security-duplicate-rule:tor-778b2123eb41ae42:allow:appointment.read"
    ) in report.findings


def test_replay_report_is_content_addressed(tmp_path: Path):
    report = {"schema": "test", "passed": False}
    path = tmp_path / "report.json"
    write_b03_replay_report(path, report)
    payload = json.loads(path.read_text(encoding="utf-8"))
    claimed_digest = payload.pop("report_content_sha256")
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    assert claimed_digest == hashlib.sha256(canonical).hexdigest()


def test_dropped_authorization_policy_fails_closed():
    requirements, revision, _ = _payroll()
    nodes = dict(revision.graph.nodes)
    edges = dict(revision.graph.edges)
    api = next(node for node in nodes.values() if node.type is NodeType.API)
    behavior = dict(api.properties["behavior"])
    policy_id = behavior["authorization_policy_ids"][0]
    behavior["authorization_policy_ids"] = []
    nodes[api.id] = Node(
        id=api.id,
        type=api.type,
        properties={**api.properties, "behavior": behavior},
    )
    nodes.pop(policy_id)
    edges = {
        edge_id: edge
        for edge_id, edge in edges.items()
        if not (edge.type is EdgeType.SECURED_BY and edge.target_id == policy_id)
    }
    report = verify_b03_obligation_preservation(
        "payroll", requirements, _revision_with(revision, nodes=nodes, edges=edges)
    )
    assert any(item.startswith("authorization-policy-dropped:") for item in report.findings)


def test_altered_authorization_policy_binding_fails_closed():
    requirements, revision, _ = _payroll()
    nodes = dict(revision.graph.nodes)
    api = next(node for node in nodes.values() if node.type is NodeType.API)
    behavior = dict(api.properties["behavior"])
    policy_id = behavior["authorization_policy_ids"][0]
    policy = nodes[policy_id]
    policy_behavior = dict(policy.properties["behavior"])
    policy_behavior["rules"] = []
    nodes[policy_id] = Node(
        id=policy.id,
        type=policy.type,
        properties={**policy.properties, "behavior": policy_behavior},
    )
    nodes[api.id] = Node(
        id=api.id,
        type=api.type,
        properties={**api.properties, "behavior": behavior},
    )
    report = verify_b03_obligation_preservation(
        "payroll", requirements, _revision_with(revision, nodes=nodes)
    )
    assert f"authorization-policy-rules-empty:{policy_id}" in report.findings


def test_altered_validation_payload_fails_closed():
    requirements, revision, _ = _payroll()
    req = next(iter(requirements.nodes.values()))
    changed_requirement = req.model_copy(
        update={"acceptance_criteria": ("Base salary must be nonnegative.",)}
    )
    requirements = requirements.model_copy(
        update={"nodes": {**requirements.nodes, req.id: changed_requirement}}
    )
    nodes = dict(revision.graph.nodes)
    nodes["invariant:salary"] = Node(
        id="invariant:salary",
        type=NodeType.INVARIANT,
        properties={
            "source_requirement_ids": [req.id],
            "behavior": {
                "invariant_id": "salary.nonnegative",
                "description": "Base salary must be negative.",
                "expression": {"op": "literal", "value": False},
            },
        },
    )
    report = verify_b03_obligation_preservation(
        "payroll", requirements, _revision_with(revision, nodes=nodes)
    )
    assert "validation-obligation-not-preserved:" + req.id in report.findings
    assert "validation-payload-altered:invariant:salary" in report.findings


def test_dropped_validation_obligation_fails_closed():
    requirements, revision, _ = _payroll()
    req = next(iter(requirements.nodes.values()))
    requirements = requirements.model_copy(
        update={
            "nodes": {
                **requirements.nodes,
                req.id: req.model_copy(
                    update={"acceptance_criteria": ("Base salary must be nonnegative.",)}
                ),
            }
        }
    )
    report = verify_b03_obligation_preservation("payroll", requirements, revision)
    assert "validation-obligation-not-preserved:" + req.id in report.findings


def test_duplicated_operation_identity_fails_closed():
    requirements, revision, _ = _payroll()
    nodes = dict(revision.graph.nodes)
    api = next(node for node in nodes.values() if node.type is NodeType.API)
    nodes["api:duplicate"] = Node(
        id="api:duplicate", type=NodeType.API, properties=dict(api.properties)
    )
    report = verify_b03_obligation_preservation(
        "payroll", requirements, _revision_with(revision, nodes=nodes)
    )
    assert any(item.startswith("duplicate-operation-id:") for item in report.findings)
    assert "operation-outside-source-contract:api:duplicate" in report.findings


def test_unsupported_family_fails_closed():
    requirements, revision, _ = _payroll()
    report = verify_b03_obligation_preservation(
        "payroll",
        requirements,
        revision,
        source_family="unregistered.requirements",
    )
    assert "unsupported-source-family:unregistered.requirements" in report.findings
    assert report.passed is False


def test_unsupported_destination_family_fails_closed():
    requirements, revision, _ = _payroll()
    report = verify_b03_obligation_preservation(
        "payroll",
        requirements,
        revision,
        destination_family="unregistered.isr.family",
    )
    assert "unsupported-destination-family:unregistered.isr.family" in report.findings
    assert report.passed is False


def test_dropped_effect_binding_fails_closed():
    requirements, revision, _ = _payroll()
    req = next(iter(requirements.nodes.values()))
    nodes = dict(revision.graph.nodes)
    nodes["effect:transfer"] = Node(
        id="effect:transfer",
        type=NodeType.EFFECT,
        properties={
            "source_requirement_ids": [req.id],
            "behavior": {"effect_kind": "transfer"},
        },
    )
    edges = dict(revision.graph.edges)
    edges["causes-effect:transfer"] = Edge(
        id="causes-effect:transfer",
        type=EdgeType.CAUSES_EFFECT,
        source_id=next(
            node.id for node in nodes.values() if node.type is NodeType.SERVICE
        ),
        target_id="effect:transfer",
    )
    requirements = requirements.model_copy(
        update={
            "nodes": {
                **requirements.nodes,
                req.id: req.model_copy(
                    update={"statement": "The system shall transfer funds."}
                ),
            }
        }
    )
    report = verify_b03_obligation_preservation(
        "payroll",
        requirements,
        _revision_with(revision, nodes=nodes, edges=edges),
    )
    assert not any(item.startswith("effect-obligation-not-preserved:") for item in report.findings)
    edges.pop("causes-effect:transfer")
    nodes.pop("effect:transfer")
    report_without_binding = verify_b03_obligation_preservation(
        "payroll",
        requirements,
        _revision_with(revision, nodes=nodes, edges=edges),
    )
    assert "effect-obligation-not-preserved:" + req.id + ":transfer" in report_without_binding.findings


def test_altered_effect_payload_fails_closed():
    requirements, revision, _ = _payroll()
    req = next(iter(requirements.nodes.values()))
    requirement = req.model_copy(
        update={"statement": "The system shall transfer funds."}
    )
    requirements = requirements.model_copy(
        update={"nodes": {**requirements.nodes, req.id: requirement}}
    )
    nodes = dict(revision.graph.nodes)
    service_id = next(
        node.id for node in nodes.values() if node.type is NodeType.SERVICE
    )
    nodes["effect:transfer"] = Node(
        id="effect:transfer",
        type=NodeType.EFFECT,
        properties={
            "source_requirement_ids": [req.id],
            "behavior": {"effect_kind": "refund"},
        },
    )
    edges = dict(revision.graph.edges)
    edges["causes-effect:transfer"] = Edge(
        id="causes-effect:transfer",
        type=EdgeType.CAUSES_EFFECT,
        source_id=service_id,
        target_id="effect:transfer",
    )
    report = verify_b03_obligation_preservation(
        "payroll", requirements, _revision_with(revision, nodes=nodes, edges=edges)
    )
    assert "effect-obligation-not-preserved:" + req.id + ":transfer" in report.findings
    assert "unsupported-or-altered-effect-carrier:effect:transfer" in report.findings


def test_loss_budget_rejects_unbound_effect_carrier():
    requirements, revision, _ = _payroll()
    nodes = dict(revision.graph.nodes)
    nodes["effect:unknown"] = Node(
        id="effect:unknown",
        type=NodeType.EFFECT,
        properties={"behavior": {"effect_kind": "unregistered"}},
    )
    service_id = next(
        node.id for node in nodes.values() if node.type is NodeType.SERVICE
    )
    edges = dict(revision.graph.edges)
    edges["causes-effect:unknown"] = Edge(
        id="causes-effect:unknown",
        type=EdgeType.CAUSES_EFFECT,
        source_id=service_id,
        target_id="effect:unknown",
    )
    report = verify_b03_obligation_preservation(
        "payroll", requirements, _revision_with(revision, nodes=nodes, edges=edges)
    )
    assert "unsupported-or-altered-effect-carrier:effect:unknown" in report.findings
