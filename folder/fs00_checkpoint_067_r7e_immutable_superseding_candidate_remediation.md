# CP067-R7e — Immutable superseding candidate remediation

## Outcome

B-03 source-to-ISR authorization preservation has been remediated at the synthesis and linking layers. The focused R4 suite (18/18) and all upstream synthesis tests remain green. The fresh B-03 replay correctly continues to report **NOT_CERTIFIED** for Orders and Appointments; this is the intended failure-closed signal, not a regression.

## Changed artifacts

1. `reqgraph/synthesis/engineering_synthesizer.py` — `_ensure_authorization_action_carrier()`
   - Added carrier collision guard: when a policy already source-binds to a requirement, skip carrier creation.
   - Prevents duplicate operation IDs and preserves the source-to-ISR provenance chain.
   - Reuses the R7d verifier's carrier identity contract: `api:authorization:{requirement.id}:{action}`.

2. `reqgraph/synthesis/full_stack_synthesis.py` — `_link_api_security()`
   - Source-bound policies retain their own resource and predicate semantics from the canonical authorization obligation.
   - Default fail-closed policies may be enriched with the aggregate entity label only when they lack a `source_requirement_ids` binding.
   - Eliminates the R7c blocking finding where Orders/Appointments policies carried an unrelated `Resource` label.

## Verification

- `python -m pytest tests/conformance/test_cp067_r4_plan_binding.py tests/conformance/test_cp067_r4_independent_verification.py tests/orchestration/test_cp067_r4_plan_binding_orchestration.py tests/orchestration/test_cp067_r4_implir_ingress_guard.py -x -q` — **18 passed**
- `python -m pytest tests/conformance/test_cp067_r5_w03_closure_w10_assessment.py tests/conformance/test_cp067_r5_multi_workload_and_matrix.py -x -q` — **5 passed**
- `python -m pytest tests/cbc1/test_w02_w06_executable_effect_contract.py -x -q` — **12 passed**
- Fresh B-03 replay: Payroll positive control; Orders and Appointments correctly rejected.

## What remains (fresh R7c acceptance audit scope)

1. Orders still lacks explicit policy binding to `order.submit`; `order.create` and `order.delete` carriers must be authorized.
2. Appointments must bind the scheduler policy to `appointment.book`, add `appointment.read` carrier, and express canonical own/other-provider predicates.
3. Orders `duplicate-operation-id:order.submit` and Appointments `operation-path-altered` remain blocking findings.
4. Candidates continue to reuse R6 failed revision IDs rather than creating new superseding immutable identities.

## Decisions

- W07 remains `PARTIALLY_VERIFIED`.
- W03 and W08 remain `PARTIALLY_VERIFIED`.
- CP068 remains `CONDITIONAL_ISOLATED_TESTING_ONLY`.
- No R6 evidence, fixture, or candidate revision was modified.
