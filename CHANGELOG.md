# Changelog

Both registries version together.

## [1.4.0] - 2026-12-30

- **55 extension fields** (was 49): registers the oversight ruling receipt
  members the reference implementation emits, all signed-payload.
  `judged_action_refs`, `ruling` and `reviewer` are defined in Section 5.13 of
  the -09 draft. `agreement_version`, `evidence_manifest` and
  `challenge_deadline` come from the next draft edition, number open.
- That next edition also holds the required `reviewer.authority` grant,
  `adjudicator` and `supersedes` on an appeal; none of them is in -09.
- **10 type namespaces** (was 9): registers
  `protectmcp:lifecycle:oversight_ruling`, defined in Sections 5.13 and 13.3 of
  the -09 draft, and adds it to the wire vocabulary receipt types.

## [1.3.0] - 2026-10-24

- **49 extension fields** (was 48): registers `response_provenance`, the
  Golden-Vector Provenance response hash (`responseHash` plus
  `fixedPointVersion`), signed-payload, requested in issue #10. First
  third-party entry; change controller is the GVP maintainer.

## [1.2.0] - 2026-10-19

- **48 extension fields** (was 47): registers `invocation_ref`, the opaque
  producer-asserted tool-invocation identifier the reference implementation
  emits. Normative profile definition pending; the entry states the
  non-binding semantics so the emitted member resolves.

## [1.1.0] - 2026-09-01

- **47 extension fields** (was 46): registers `seq`, the per-chain
  counter shipped and emitting in production.

## [1.0.0] - 2026-09-01

Initial contents, generated from Sections 12.1 and 12.2 of
`draft-marques-asqav-compliance-receipts-09` rather than transcribed by hand, so the registry and
the document cannot drift apart on their first edit.

- **46 extension fields**: 44 `signed-payload`, 1 `envelope-level`, 1 `signing-time declaration`
  (`witness_policy`, annotated "not a wire member").
- **9 type namespaces**: `protectmcp:acknowledgment`, `protectmcp:decision`,
  `protectmcp:restraint`, `protectmcp:lifecycle`, `protectmcp:lifecycle:configuration_change`,
  `protectmcp:lifecycle:risk_acceptance`, `protectmcp:lifecycle:code_authorship`,
  `protectmcp:observation`, `protectmcp:observation:result_bound`.
- JSON Schemas for both files, and the registration process in `REGISTRATION.md`.

No third-party entries. Nothing is pre-registered on anyone's behalf.

### Known not-yet-registered

These ship in the platform or are defined in the in-flight draft revision but are **not** in the
initial contents, because the initial contents are exactly what the -09 registry sections list:

- `seq` — the per-chain counter, shipped and emitting in production.
- `beacon_ref` — the earliest-time bound.
- `human_approval`, `owasp_agentic_top10`, and the
  `protectmcp:lifecycle:oversight_ruling` sub-namespace and its fields.

They are added when the draft sections that define them land, so the registry keeps tracking the
document rather than running ahead of it.
