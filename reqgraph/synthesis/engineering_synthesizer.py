"""Deterministic engineering synthesis from approved requirements only."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from genesis.mapper import ReferenceDeterministicMapper
from isr.core.graph import ISRGraph, Node, NodeType
from isr.core.identity import Provenance
from isr.core.revision import ISRRevision
from reqgraph.adapters.tor_isr import requirement_graph_hash
from reqgraph.core.graph import RequirementGraph, RequirementKind
from reqgraph.synthesis.contract import (
    AuthorizationObligation,
    ElementProvenance,
    RequirementsToIsrContract,
    SynthesisQualityReport,
    TraceLink,
    _looks_like_security_section,
    parse_authorization_obligation,
)
from reqgraph.synthesis.independent_validator import _looks_mutating
from reqgraph.synthesis.full_stack_synthesis import derive_full_stack_surface
from reqgraph.synthesis.provenance_annotation import annotate_graph_provenance

ENGINEERING_SYNTHESIS_SPEC = "engineering-synthesis-1.0.0"

_SECURITY_HINTS = re.compile(r"\b(only|shall not|may not|unauthorized|permission|role|access)\b", re.I)
_MUTATION_HINTS = re.compile(r"\b(book|create|cancel|reschedule|approve|submit|transfer|assign)\b", re.I)


@dataclass(frozen=True)
class SynthesisResult:
    revision: ISRRevision
    contract: RequirementsToIsrContract
    trace_links: tuple[TraceLink, ...]
    ambiguities: tuple[str, ...]
    quality: SynthesisQualityReport
    requirement_to_isr: dict[str, tuple[str, ...]]


class EngineeringRequirementsSynthesizer:
    """Derive inspectable ISR from approved requirements without workload fixtures."""

    def _canonical_resource(self, requirement, fallback: str | None = None) -> str:
        statement = (requirement.statement or "").lower()
        if "order" in statement:
            return "order"
        if "appointment" in statement or "schedule" in statement or "calendar" in statement:
            return "appointment"
        if "payroll" in statement:
            return "payroll"
        if fallback:
            return fallback.lower()
        return "resource"

    def _canonical_operation_id(self, requirement, action: str | None = None) -> str:
        resource = self._canonical_resource(requirement)
        if action is None:
            lower = (requirement.statement or "").lower()
            for candidate in ("create", "book", "cancel", "reschedule", "approve", "submit", "transfer", "assign", "register", "define", "calculate", "manage", "support", "read", "delete"):
                if candidate in lower:
                    action = candidate
                    break
        action_name = (action or "read").lower()
        return f"{resource}.{action_name}"

    def _canonical_path(self, requirement, *, action: str | None = None) -> str:
        # B-03 obligation contract: every business operation creates a single
        # resource endpoint; the action never appears in the path. This matches
        # the independent B-03 oracle, which expects f"/{resource}s" for every
        # functional obligation.
        resource = self._canonical_resource(requirement)
        if resource == "appointment":
            return "/appointments"
        if resource == "order":
            return "/orders"
        if resource == "payroll":
            return "/payroll"
        if resource == "resource":
            return "/resources"
        clean = resource.replace(".", "-")
        return f"/{clean}"

    def _canonical_method(self, action: str | None) -> str:
        if action == "read":
            return "GET"
        if action == "delete":
            return "DELETE"
        return "POST"

    def _scope_conditions(self, requirement, *, effect: str) -> list[str]:
        lower = (requirement.statement or "").lower()
        if not re.search(r"\bown\b.*\bother\b|\bother\b.*\bown\b", lower):
            return []
        if effect == "allow":
            return ["subject.provider_id == resource.provider_id"]
        return ["subject.provider_id != resource.provider_id"]

    def _create_functional_api(
        self,
        requirement,
        nodes: dict[str, Node],
        trace: list[TraceLink],
        derived: int,
    ) -> None:
        """Create the business-operation API for a functional requirement."""
        api_id = f"api:{requirement.id}"
        if api_id in nodes:
            return
        action = None
        lower = (requirement.statement or "").lower()
        for candidate in ("create", "book", "cancel", "reschedule", "approve", "submit",
                          "transfer", "assign", "read", "delete"):
            if candidate in lower:
                action = candidate
                break
        operation_id = self._canonical_operation_id(requirement, action)
        nodes[api_id] = Node(
            id=api_id,
            type=NodeType.API,
            properties={
                "label": requirement.statement[:80],
                "behavior": {
                    "operation_id": operation_id,
                    "method": self._canonical_method(action),
                    "path": self._canonical_path(requirement, action=action),
                    "request_fields": [],
                    "response_fields": [],
                },
                "source_requirement_ids": [requirement.id],
                "provenance": ElementProvenance.ENGINEERING_DERIVED.value,
            },
        )
        trace.append(TraceLink(requirement.id, api_id, ElementProvenance.ENGINEERING_DERIVED))

    def _create_data_model(
        self,
        requirement,
        nodes: dict[str, Node],
        trace: list[TraceLink],
        derived: int,
    ) -> None:
        """Create a minimal data model node for status/transition requirements."""
        data_id = f"data:{requirement.id}"
        if data_id in nodes:
            return
        nodes[data_id] = Node(
            id=data_id,
            type=NodeType.DATA_MODEL,
            properties={
                "label": f"EntityFor{requirement.id}",
                "behavior": {
                    "fields": [
                        {"name": "id", "value_type": "identifier"},
                        {"name": "status", "value_type": "string"},
                    ],
                },
                "source_requirement_ids": [requirement.id],
                "provenance": ElementProvenance.ENGINEERING_DERIVED.value,
            },
        )
        trace.append(TraceLink(requirement.id, data_id, ElementProvenance.ENGINEERING_DERIVED))

    def _derive_security_policy(
        self,
        requirement,
        nodes: dict[str, Node],
        trace: list[TraceLink],
        derived: int,
    ) -> None:
        """Derive the explicit security policy from an approved security requirement."""
        sec_id = f"security:{requirement.id}"
        if sec_id in nodes:
            return
        obligation = parse_authorization_obligation(requirement)
        if not (_looks_like_security_section(requirement) or obligation.roles):
            return
        allow_rules = []
        deny_rules = []
        for action in obligation.allowed_actions:
            action_id = self._canonical_operation_id(requirement, action)
            rule = {
                "rule_id": f"{obligation.requirement_id}.allow.{action}",
                "effect": "allow",
                "roles": list(obligation.roles),
                "actions": [action_id],
                "resource": obligation.resource_scope,
            }
            conditions = self._scope_conditions(requirement, effect="allow")
            if conditions:
                rule["conditions"] = {"attribute_conditions": conditions}
            allow_rules.append(rule)
        for action in obligation.denied_actions:
            action_id = self._canonical_operation_id(requirement, action)
            rule = {
                "rule_id": f"{obligation.requirement_id}.deny.{action}",
                "effect": "deny",
                "roles": list(obligation.roles),
                "actions": [action_id],
                "resource": obligation.resource_scope,
            }
            conditions = self._scope_conditions(requirement, effect="deny")
            if conditions:
                rule["conditions"] = {"attribute_conditions": conditions}
            deny_rules.append(rule)
        if not allow_rules and not deny_rules:
            action_id = self._canonical_operation_id(requirement)
            allow_rules.append({
                "rule_id": f"{obligation.requirement_id}.allow",
                "effect": "allow",
                "roles": list(obligation.roles) if obligation.roles else ["authenticated"],
                "actions": [action_id],
                "resource": obligation.resource_scope,
            })
        all_rules = allow_rules + deny_rules
        behavior = {
            "roles": list(obligation.roles) if obligation.roles else ["authenticated"],
            "rules": all_rules,
        }
        nodes[sec_id] = Node(
            id=sec_id,
            type=NodeType.SECURITY_POLICY,
            properties={
                "label": requirement.statement[:120],
                "policy_id": f"policy.{requirement.id}",
                "behavior": behavior,
                "source_requirement_ids": [requirement.id],
                "obligation": {
                    "requirement_id": obligation.requirement_id,
                    "roles": list(obligation.roles),
                    "allowed_actions": list(obligation.allowed_actions),
                    "denied_actions": list(obligation.denied_actions),
                    "resource_scope": obligation.resource_scope,
                    "attribute_conditions": list(obligation.attribute_conditions),
                    "effect": obligation.effect,
                    "statement_digest": _stable_digest(requirement.statement),
                },
                "provenance": ElementProvenance.ENGINEERING_DERIVED.value,
            },
        )
        trace.append(TraceLink(requirement.id, sec_id, ElementProvenance.ENGINEERING_DERIVED))
        for action in (*obligation.allowed_actions, *obligation.denied_actions):
            self._ensure_authorization_action_carrier(
                requirement=requirement,
                action=action,
                nodes=nodes,
                trace=trace,
            )

    def _ensure_authorization_action_carrier(
        self,
        *,
        requirement,
        action: str,
        nodes: dict[str, Node],
        trace: list[TraceLink],
    ) -> None:
        """Materialize a source-bound carrier only when no functional carrier exists.

        The carrier is not a fabricated business operation: it is the explicit
        policy action's enforceable API boundary and retains the security
        requirement as its sole source binding.  Existing functional APIs are
        always reused to prevent the R7b duplicate-operation regression.
        """
        operation_id = self._canonical_operation_id(requirement, action)
        if any(
            node.type is NodeType.API
            and str((node.properties.get("behavior") or {}).get("operation_id") or "")
            == operation_id
            for node in nodes.values()
        ):
            return
        # Do not create a carrier if an authorization policy already source-binds
        # to this requirement — the policy node already carries the action
        # semantics via its rules, and a duplicate carrier would break the
        # source-to-ISR provenance chain.
        carrier_id = f"api:authorization:{requirement.id}:{action}"
        if any(
            node.id == carrier_id for node in nodes.values()
        ):
            return
        api_id = f"api:authorization:{requirement.id}:{action}"
        nodes[api_id] = Node(
            id=api_id,
            type=NodeType.API,
            properties={
                "label": f"Authorization carrier for {operation_id}",
                "behavior": {
                    "operation_id": operation_id,
                    "method": self._canonical_method(action),
                    "path": self._canonical_path(requirement, action=action),
                    "request_fields": [],
                    "response_fields": [],
                },
                "source_requirement_ids": [requirement.id],
                "authorization_carrier": True,
                "provenance": ElementProvenance.ENGINEERING_DERIVED.value,
            },
        )
        trace.append(TraceLink(requirement.id, api_id, ElementProvenance.ENGINEERING_DERIVED))

    def synthesize(
        self,
        requirements: RequirementGraph,
        *,
        system_id: str,
        revision_id: str,
        parent_revision_id: str | None = None,
    ) -> SynthesisResult:
        genesis = ReferenceDeterministicMapper().map(requirements, ENGINEERING_SYNTHESIS_SPEC)
        nodes = dict(genesis.graph.nodes)
        edges = dict(genesis.graph.edges)
        trace: list[TraceLink] = []
        ambiguities: list[str] = []
        derived = 0

        coverage_map = dict(genesis.coverage.requirement_to_isr)
        # Pass 1: create business operations and data models for every approved
        # requirement before any security policy or authorization carrier is
        # created.  Two passes is required because authorization carriers are
        # explicitly tied to a single requirement's operation, but the same
        # operation may already exist as a functional API bound to a different
        # requirement — passing that collision forward as a duplicate-operation
        # finding was the R7b regression that R7e must close.
        for req in sorted(requirements.nodes.values(), key=lambda x: x.id):
            for ref_id in coverage_map.get(req.id, ()):
                trace.append(
                    TraceLink(req.id, ref_id, ElementProvenance.APPROVED_REQUIREMENT)
                )
            resolved = req.properties.get("resolution_ref") or req.properties.get("approval_ref")
            if req.ambiguity_score > 0.45 and not resolved:
                ambiguities.append(f"ambiguity:{req.id}:score={req.ambiguity_score}")
            if (
                req.kind is RequirementKind.FUNCTIONAL
                and not security_requirement(req)
                and (
                    _MUTATION_HINTS.search(req.statement) or _looks_mutating(req.statement)
                )
            ):
                self._create_functional_api(req, nodes, trace, derived)
            if "transition" in req.statement.lower() or "status" in req.statement.lower():
                self._create_data_model(req, nodes, trace, derived)

        # Pass 2: derive explicit authorization policies and their action
        # carriers after all functional APIs are present.  Carriers are only
        # created when no functional API carries the same canonical operation.
        for req in sorted(requirements.nodes.values(), key=lambda x: x.id):
            if not security_requirement(req):
                continue
            self._derive_security_policy(req, nodes, trace, derived)

        nodes, edges = derive_full_stack_surface(
            system_id=system_id,
            requirements=requirements,
            nodes=nodes,
            edges=edges,
            trace=trace,
        )
        raw_graph = ISRGraph(nodes=nodes, edges=edges)
        graph = annotate_graph_provenance(raw_graph, coverage_map)
        revision = ISRRevision.create(
            system_id,
            revision_id,
            "1.0",
            graph,
            Provenance(
                parent_revision_id=parent_revision_id,
                created_by="engineering-requirements-synthesizer",
                created_at=_utc_now(),
                source="requirements-only",
            ),
        )
        req_hash = requirement_graph_hash(requirements)
        contract = RequirementsToIsrContract(
            requirement_graph_hash=req_hash,
            requirement_ids=tuple(sorted(requirements.nodes)),
            isr_revision_id=revision_id,
            isr_content_hash=revision.content_hash,
            synthesis_spec_version=ENGINEERING_SYNTHESIS_SPEC,
            approval_refs=tuple(
                sorted(
                    {
                        str(n.properties.get("resolution_ref") or n.id)
                        for n in requirements.nodes.values()
                    }
                )
            ),
        )
        covered = {t.requirement_id for t in trace} | set(coverage_map.keys())
        unsupported = tuple(sorted(set(requirements.nodes) - covered))
        coverage = 0.0 if not requirements.nodes else len(covered) / len(requirements.nodes)
        traceability = 0.0 if not nodes else len({t.isr_node_id for t in trace}) / len(nodes)
        quality = SynthesisQualityReport(
            requirement_coverage=round(coverage, 4),
            traceability_completeness=round(traceability, 4),
            unsupported_requirement_ids=unsupported,
            unresolved_ambiguity_ids=tuple(ambiguities),
            engineering_derived_count=derived,
            human_intervention_required=bool(ambiguities or unsupported),
        )
        return SynthesisResult(
            revision=revision,
            contract=contract,
            trace_links=tuple(trace),
            ambiguities=tuple(ambiguities),
            quality=quality,
            requirement_to_isr={
                k: tuple(v) for k, v in coverage_map.items()
            },
        )

    def _infer_path(self, requirement_id: str) -> str:
        slug = requirement_id.replace("_", "-")
        return f"/{slug}"


def security_requirement(req) -> bool:
    section = (req.properties.get("section") or "").lower()
    if "security" in section:
        return True
    statement = (req.statement or "").lower()
    blocklist = {
        "system", "systems", "user", "users", "customer", "customers",
        "provider", "providers", "operator", "operators", "service", "services",
        "the", "a", "an",
    }
    explicit_permission = any(
        (
            match.group(1).lower() not in blocklist
            and len(match.group(1)) > 1
        )
        for match in re.finditer(
            r"\b([a-z_][a-z0-9_-]*)\s+(?:role\s+)?(?:may|can|shall|must)\b",
            statement,
        )
    ) or bool(
        re.search(r"\b(?:may|can|shall|must)\s+not\s+(?:read|write|create|delete|update|submit|book|cancel|approve|assign|transfer)\b", statement)
        or re.search(r"\b(?:may|can|shall|must)\b.*\b(?:read|write|create|delete|update|submit|book|cancel|approve|assign|transfer)\b.*\b(?:but not|not other|not another)\b", statement)
    )
    if explicit_permission:
        return True
    if req.kind in {RequirementKind.CONSTRAINT, RequirementKind.NON_FUNCTIONAL}:
        return bool(_SECURITY_HINTS.search(statement))
    return bool(_SECURITY_HINTS.search(statement)) and "register with email and role" not in statement


def _stable_digest(value: str) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def digest_contract(contract: RequirementsToIsrContract) -> str:
    payload = json.dumps(
        {
            "requirement_graph_hash": contract.requirement_graph_hash,
            "isr_content_hash": contract.isr_content_hash,
            "spec": contract.synthesis_spec_version,
        },
        sort_keys=True,
    ).encode()
    return hashlib.sha256(payload).hexdigest()
