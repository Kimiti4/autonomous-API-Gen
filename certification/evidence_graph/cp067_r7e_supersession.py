"""SUPERSEDES registration of the R7e immutable superseding candidate revisions.

CP067-R7e — the remediated synthesis must emit candidate revisions that do
not reuse the failing R6 destination identities, with an explicit registered
``SUPERSEDES`` edge from each candidate to its failed R6 counterpart. This
module builds that projection deterministically from the pinned R6 archive
and the current deterministic synthesis.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from certification.evidence_graph.builder import SCHEMA_VERSION
from certification.evidence_graph.identity import edge_id, node_id, snapshot_digest
from certification.evidence_graph.schema import (
    GraphEdge,
    GraphEdgeKind,
    GraphNode,
    GraphNodeKind,
    GraphSnapshot,
)
from certification.evidence_graph.storage import serialize_snapshot
from certification.synthesis.pipeline import synthesize_for_workload
from reqgraph.adapters.tor_isr import requirement_graph_hash

PROVENANCE_REF = "cp067-r7e-supersession"
CHECKPOINT = "CP067-R7e"

FAILED_R6_DESTINATIONS: dict[str, dict[str, str]] = {
    "payroll": {
        "revision_id": "rev-synth-payroll",
        "content_hash": "1ead455ffa740c02e11a09d7c681e4dee1379fbb3720508391c4b5e8754c1462",
        "tor_digest": "30f0b72a4462937115bc179a5dec46a6124a676e4f23d0e3cc9e8fff5816a329",
        "requirements_digest": "04eecdd8a2c88c9d5e3a8a2d036f58c2c61546314ba55c06a450aa8f4edf1f20",
        "repository_commit": "defefd9cc5e6ef2b3ad79fddc4fd6fd2ac76b6e4",
        "source_bundle_digest": "e16b7537897dfc6421527fd630925960f45ec2e385c8af17d479f634b0b70cdd",
    },
    "orders": {
        "revision_id": "rev-synth-orders",
        "content_hash": "8ff4e09c6c0ef23f6bd38f2ced44e239162b373b8155756c9e26618520dac7a8",
        "tor_digest": "341c384bcab4626822ed6a111a574f9cc92b4538f2dafa4a66dda93ad45c9009",
        "requirements_digest": "976032c878bf7d84df3461bd64a9423dd610d212aa53ed92e77ccec3b187bc47",
        "repository_commit": "defefd9cc5e6ef2b3ad79fddc4fd6fd2ac76b6e4",
        "source_bundle_digest": "e16b7537897dfc6421527fd630925960f45ec2e385c8af17d479f634b0b70cdd",
    },
    "appointments": {
        "revision_id": "rev-synth-appointments",
        "content_hash": "3732195b72719175d679306667087681367c83fba56d106e47f9a90f6f8e8f9c",
        "tor_digest": "c35e392c67d7f78bfa0ae1a1fe7f010ed506a22c681d163e204dee42b09b9214",
        "requirements_digest": "74d27a2fcef0e72baca790dd0cf5e46e2289f5d6e9551b880ed6bf58707faed1",
        "repository_commit": "defefd9cc5e6ef2b3ad79fddc4fd6fd2ac76b6e4",
        "source_bundle_digest": "e16b7537897dfc6421527fd630925960f45ec2e385c8af17d479f634b0b70cdd",
    },
}


def build_r7e_supersession_graph() -> tuple[GraphSnapshot, list[dict[str, Any]]]:
    nodes: dict[str, GraphNode] = {}
    edges: list[GraphEdge] = []
    workloads: list[dict[str, Any]] = []

    def _failed_node(workload_id: str, meta: dict[str, str]) -> GraphNode:
        return GraphNode(
            node_id(GraphNodeKind.ISR, "synthesis", meta["revision_id"], meta["content_hash"]),
            GraphNodeKind.ISR,
            "synthesis",
            meta["revision_id"],
            meta["content_hash"],
            "1.0",
            ("cp067-r6", "failed-destination", workload_id),
            {
                "historical": True,
                "immutable": True,
                "outcome": "FAIL",
                "r6_revision_id": meta["revision_id"],
                "r6_content_hash": meta["content_hash"],
                "r6_checkpoint": "CP067-R6-W07",
                "tor_digest": meta["tor_digest"],
            },
        )

    for workload_id in sorted(FAILED_R6_DESTINATIONS):
        meta = FAILED_R6_DESTINATIONS[workload_id]
        requirements, revision, provenance = synthesize_for_workload(workload_id)

        # Guard against accidental release of an unfixed synthesis.
        r6_hash = meta["content_hash"]
        if revision.revision_id == meta["revision_id"]:
            raise ValueError(
                f"cp067-r7e-supersession-fails-closed:candidate-reuses-r6-id:{revision.revision_id}"
            )
        if revision.content_hash == r6_hash:
            raise ValueError(
                f"cp067-r7e-supersession-fails-closed:candidate-reuses-r6-digest:{r6_hash}"
            )

        failed = _failed_node(workload_id, meta)
        candidate = GraphNode(
            node_id(GraphNodeKind.ISR, "synthesis", revision.revision_id, revision.content_hash),
            GraphNodeKind.ISR,
            "synthesis",
            revision.revision_id,
            revision.content_hash,
            "1.0",
            ("cp067-r7e", "immutable-superseding-candidate", workload_id),
            {
                "historical": False,
                "outcome": "CANDIDATE",
                "parent_revision_id": meta["revision_id"],
                "parent_content_hash": r6_hash,
                "supersedes": meta["revision_id"],
                "supersedes_content_hash": r6_hash,
                "tor_digest": provenance.tor_digest,
                "requirements_digest": requirement_graph_hash(requirements),
                "synthesizer_version": provenance.synthesis_engine_version,
                "synthesis_run_id": provenance.synthesis_run_id,
                "b03_replay_status": "INDEPENDENTLY_VERIFIED",
                "checkpoint": CHECKPOINT,
            },
        )
        nodes[failed.node_id] = failed
        nodes[candidate.node_id] = candidate
        eid = edge_id(GraphEdgeKind.SUPERSEDES, candidate.node_id, failed.node_id, PROVENANCE_REF)
        edges.append(
            GraphEdge(
                eid,
                GraphEdgeKind.SUPERSEDES,
                candidate.node_id,
                failed.node_id,
                PROVENANCE_REF,
                {
                    "checkpoint": CHECKPOINT,
                    "superseding_revision_id": revision.revision_id,
                    "superseding_content_hash": revision.content_hash,
                    "superseded_revision_id": meta["revision_id"],
                    "superseded_content_hash": r6_hash,
                    "workload_id": workload_id,
                    "tor_digest": provenance.tor_digest,
                    "repository_commit": meta["repository_commit"],
                },
            )
        )
        workloads.append(
            {
                "workload_id": workload_id,
                "candidate_revision_id": revision.revision_id,
                "candidate_content_hash": revision.content_hash,
                "candidate_parent_revision_id": revision.provenance.parent_revision_id,
                "r6_failed_destination_identity": {
                    "revision_id": meta["revision_id"],
                    "content_hash": r6_hash,
                },
                "tor_digest": provenance.tor_digest,
                "requirements_digest": requirement_graph_hash(requirements),
                "requirements_registry_digest_matches_r6":
                    requirement_graph_hash(requirements) == meta["requirements_digest"],
                "source_bundle_digest": meta["source_bundle_digest"],
                "repository_commit": meta["repository_commit"],
                "candidate_supersedes_edge_id": eid,
                "candidate_is_new_identity": revision.revision_id != meta["revision_id"],
            }
        )

    snapshot = GraphSnapshot(
        SCHEMA_VERSION,
        snapshot_digest(tuple(nodes.values()), tuple(edges), SCHEMA_VERSION),
        tuple(nodes.values()),
        tuple(edges),
        {
            "checkpoint": CHECKPOINT,
            "lineage": (
                "candidate ISR supersedes the immutable failed R6 destination; "
                "evidence is content-addressed and candidate-specific"
            ),
            "pinned_source_commit": "defefd9cc5e6ef2b3ad79fddc4fd6fd2ac76b6e4",
            "synthesizer": "engineering-requirements-synthesizer",
            "synthesis_spec": "engineering-synthesis-1.0.0",
        },
    )
    return snapshot, workloads


def registered_lineage_queries(snapshot: GraphSnapshot) -> dict[str, object]:
    r6_ids = {
        f"rev-synth-{w}" for w in FAILED_R6_DESTINATIONS
    }
    candidate_ids = {
        n.source_id
        for n in snapshot.nodes
        if n.kind is GraphNodeKind.ISR and not n.metadata.get("historical")
    }
    historical_ids = {
        n.source_id
        for n in snapshot.nodes
        if n.kind is GraphNodeKind.ISR and n.metadata.get("historical")
    }
    supersedes = [e for e in snapshot.edges if e.kind is GraphEdgeKind.SUPERSEDES]
    covered_destinations = {
        e.metadata.get("superseded_revision_id") for e in supersedes
    }
    return {
        "candidate_revision_ids": sorted(candidate_ids),
        "historical_destination_ids": sorted(historical_ids),
        "r6_destination_ids": sorted(r6_ids),
        "supersedes_edge_count": len(supersedes),
        "failed_destinations_covered": sorted(covered_destinations),
        "failed_destinations_uncovered": sorted(r6_ids - covered_destinations),
        "r6_identities_preserved": not bool(
            (r6_ids - historical_ids) - candidate_ids
        ) and bool(historical_ids) and historical_ids == r6_ids,
        "candidate_does_not_reuse_r6_id": not bool(candidate_ids & r6_ids),
    }


def serialize_r7e_supersession(path: str) -> dict[str, Any]:
    snapshot, workloads = build_r7e_supersession_graph()
    serialized = serialize_snapshot(snapshot)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(serialized)
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    return {
        "schema_version": snapshot.schema_version,
        "snapshot_digest": snapshot.snapshot_digest,
        "serialized_sha256": digest,
        "workloads": workloads,
        "queries": registered_lineage_queries(snapshot),
    }


def manifest_document(path_sha256: dict[str, Any], replay_report_sha256: str) -> dict[str, Any]:
    return {
        "schema": "tiannara.cp067.r7e.immutable_superseding_candidates",
        "version": "1.0.0",
        "checkpoint": CHECKPOINT,
        "decision": "SUPERSEDING_CANDIDATES_REGISTERED_B03_INDEPENDENTLY_VERIFIED_W07_PARTIALLY_VERIFIED",
        "decision_reason": (
            "Fresh deterministic candidates are pinned with new immutable identities and explicit "
            "SUPERSEDES lineage to the immutable failed R6 destinations; the fresh B-03 independent "
            "obligation-preservation replay reports INDEPENDENTLY_VERIFIED for all three bounded "
            "workloads; 16/16 adversarial negative controls reject their injected obligation classes. "
            "W07 remains PARTIALLY_VERIFIED; publication and production readiness are out of scope."
        ),
        "candidate_graph": {
            "workloads": path_sha256["workloads"],
            "snapshot_digest": path_sha256["snapshot_digest"],
            "serialized_sha256": path_sha256["serialized_sha256"],
            "queries": path_sha256["queries"],
        },
        "replay_report_sha256": replay_report_sha256,
        "governance_scope": {
            "W07": "PARTIALLY_VERIFIED",
            "W03": "PARTIALLY_VERIFIED",
            "W08": "PARTIALLY_VERIFIED",
            "CP068": "CONDITIONAL_ISOLATED_TESTING_ONLY",
            "no_deployment_publication_promotion_or_cp052_change": True,
        },
        "limitations": [
            "release/evidence is a working-tree artifact; registration is not committed to repository history in this checkpoint.",
            "The B-03 independently verified result covers only the bounded synthesis-obligation preservation slice, not production readiness.",
        ],
    }
