"""CP067-R7e — immutable superseding candidate contract.

These tests pin the SUPERSEDES lineage contract for the R7e remediation:

- synthesizer emits new immutable candidate identities (never the failed
  R6 revision IDs / content hashes);
- an explicit ``SUPERSEDES`` edge is registered from each candidate to its
  failed R6 destination;
- the failed R6 destinations are preserved as immutable historical nodes;
- the serialized snapshot is content-addressed and round-trip stable.
"""
from __future__ import annotations

import json
import sys

import pytest

from certification.evidence_graph.cp067_r7e_supersession import (
    FAILED_R6_DESTINATIONS,
    PROVENANCE_REF,
    build_r7e_supersession_graph,
    registered_lineage_queries,
    serialize_r7e_supersession,
)
from certification.evidence_graph.schema import GraphEdgeKind, GraphNodeKind
from certification.evidence_graph.storage import serialize_snapshot


@pytest.fixture(scope="module")
def built():
    snapshot, workloads = build_r7e_supersession_graph()
    return snapshot, workloads


def test_candidates_are_new_identities_never_r6(built):
    _, workloads = built
    assert len(workloads) == 3
    for w in workloads:
        r6 = FAILED_R6_DESTINATIONS[w["workload_id"]]
        assert w["candidate_revision_id"] != r6["revision_id"]
        assert w["candidate_is_new_identity"] is True


def test_candidates_do_not_reuse_r6_content_hash(built):
    _, workloads = built
    for w in workloads:
        r6 = FAILED_R6_DESTINATIONS[w["workload_id"]]
        assert w["candidate_content_hash"] != r6["content_hash"]


def test_requirements_registry_digest_matches_r6(built):
    _, workloads = built
    for w in workloads:
        assert w["requirements_registry_digest_matches_r6"] is True
        r6 = FAILED_R6_DESTINATIONS[w["workload_id"]]
        assert w["requirements_digest"] == r6["requirements_digest"]


def test_supersedes_edges_registered_exactly_once_per_workload(built):
    snapshot, _ = built
    supersedes = [e for e in snapshot.edges if e.kind is GraphEdgeKind.SUPERSEDES]
    assert len(supersedes) == 3
    for edge in supersedes:
        assert edge.provenance_ref == PROVENANCE_REF
        assert edge.metadata["workload_id"] in FAILED_R6_DESTINATIONS
        assert edge.metadata["repository_commit"] == "defefd9cc5e6ef2b3ad79fddc4fd6fd2ac76b6e4"
    destinations = {e.metadata["superseded_revision_id"] for e in supersedes}
    assert destinations == {m["revision_id"] for m in FAILED_R6_DESTINATIONS.values()}


def test_failed_r6_destinations_preserved_as_immutable_historical_nodes(built):
    snapshot, _ = built
    historical = {n.source_id: n for n in snapshot.nodes if n.kind is GraphNodeKind.ISR}
    for workload_id, meta in FAILED_R6_DESTINATIONS.items():
        node = historical[meta["revision_id"]]
        assert node.metadata["immutable"] is True
        assert node.metadata["historical"] is True
        assert node.metadata["outcome"] == "FAIL"
        assert node.content_digest == meta["content_hash"]


def test_registered_lineage_queries_fail_closed(built):
    snapshot, _ = built
    queries = registered_lineage_queries(snapshot)
    assert queries["candidate_does_not_reuse_r6_id"] is True
    assert queries["failed_destinations_uncovered"] == []
    assert queries["r6_identities_preserved"] is True
    assert queries["supersedes_edge_count"] == 3
    assert set(queries["failed_destinations_covered"]) == {
        m["revision_id"] for m in FAILED_R6_DESTINATIONS.values()
    }
    assert set(queries["candidate_revision_ids"]) == {
        f"rev-synth-{w}-r7e" for w in FAILED_R6_DESTINATIONS
    }


def test_serialize_round_trip_preserves_snapshot_digest(built):
    snapshot, _ = built
    serialized = serialize_snapshot(snapshot)
    payload = json.loads(serialized)
    assert payload["snapshot_digest"] == snapshot.snapshot_digest
    assert payload["schema_version"] == snapshot.schema_version
    # Determinism: re-serializing the same snapshot is byte-identical.
    assert serialize_snapshot(snapshot) == serialized


def test_build_graph_has_one_node_per_endpoint(built):
    snapshot, _ = built
    assert len(snapshot.nodes) == 6
    assert len(snapshot.edges) == 3


def test_supersession_fails_closed_if_synthesizer_reuses_r6_id(monkeypatch, tmp_path):
    module = sys.modules["certification.evidence_graph.cp067_r7e_supersession"]

    class FakeRevision:
        pass

    def fake_synthesize(workload_id):
        revision = FakeRevision()
        revision.revision_id = FAILED_R6_DESTINATIONS[workload_id]["revision_id"]
        revision.content_hash = "0" * 64
        return object(), revision, object()

    monkeypatch.setattr(module, "synthesize_for_workload", fake_synthesize)
    with pytest.raises(ValueError, match="candidate-reuses-r6-id"):
        module.build_r7e_supersession_graph()


def test_supersession_fails_closed_if_synthesizer_reuses_r6_digest(monkeypatch):
    module = sys.modules["certification.evidence_graph.cp067_r7e_supersession"]

    class FakeRevision:
        pass

    def fake_synthesize(workload_id):
        revision = FakeRevision()
        revision.revision_id = f"rev-synth-{workload_id}-forged"
        revision.content_hash = FAILED_R6_DESTINATIONS[workload_id]["content_hash"]
        return object(), revision, object()

    monkeypatch.setattr(module, "synthesize_for_workload", fake_synthesize)
    with pytest.raises(ValueError, match="candidate-reuses-r6-digest"):
        module.build_r7e_supersession_graph()
