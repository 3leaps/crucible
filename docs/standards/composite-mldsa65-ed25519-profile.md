---
title: "Composite ML-DSA-65 + Ed25519 Proof Suite and Key Representation Profile"
description: "Proposed RFC 10073 composite ML-DSA-65 + Ed25519 proof-suite and raw key-representation profile for identity-evidence, approval-decision, and action-grant contracts"
category: "standards"
status: "draft"
version: "0.0.0"
lastUpdated: "2026-12-11"
maintainer: "core-standards"
reviewers: ["architecture", "security"]
approvers: ["lead-maintainer"]
tags: ["cryptography", "post-quantum", "proof-suite", "identity-evidence"]
content_license: "CC0"
relatedDocs:
  - "docs/standards/identity-evidence-request-contract.md"
  - "docs/standards/approval-decision-contract.md"
  - "docs/standards/action-grant-contract.md"
audience: "implementers"
---

# Composite ML-DSA-65 + Ed25519 Proof Suite and Key Representation Profile

**Status: Proposed (`v0`).** This profile remains `proposed` until an
independent dual-oracle conformance pack covering all required negative classes
below is promoted in a subsequent release. Existing Ed25519 identifiers,
schemas, and signed inputs are untouched and retain their exact meaning.

## 1. Profile Identifiers

| Role               | Identifier                                                                                    |
| ------------------ | --------------------------------------------------------------------------------------------- |
| Proof suite        | `urn:3leaps:crucible:identity-evidence:proof-suite:mldsa65-ed25519-sha512-rfc10073-strict:v0` |
| Key representation | `urn:3leaps:crucible:identity-evidence:key-rep:mldsa65-ed25519-raw:v0`                        |

- The proof-suite identifier selects the RFC 10073 §6 `id-MLDSA65-Ed25519-SHA512`
  construction combined with the strict Ed25519 classical verification rules
  defined in §3.
- The key-representation identifier names the ordered raw composite public key
  encoding defined in §2.

## 2. Wire Encodings and Exact Lengths

- **Composite public key (`mldsa65-ed25519-raw:v0`):** exact **1,984 bytes** =
  raw ML-DSA-65 public key (**1,952 bytes**) `||` raw Ed25519 public key
  (**32 bytes**).
- **Composite signature:** exact **3,373 bytes** = raw ML-DSA-65 signature
  (**3,309 bytes**) `||` raw Ed25519 signature (**64 bytes**).
- **Base64 wire encoding (`signature_b64`):** exact **4,500 characters** of
  canonical padded standard Base64 (`minLength: 4500`, `maxLength: 4500`,
  pattern `^[A-Za-z0-9+/]+[AQgw]==$`, enforcing zero trailing bits before `==`).
  Contracts carrying this proof MUST validate the decoded 3,373-byte length and
  MUST NOT reuse a 4,096-character ceiling intended for legacy Ed25519
  signatures.

Any key or signature whose byte length differs from these exact sizes MUST be
rejected as `invalid_proof`.

## 3. Construction and Verification Rules (RFC 10073 §6)

1. **Label and message representative.** Verification follows
   [RFC 10073 §6](https://www.rfc-editor.org/rfc/rfc10073.html#section-6) for
   `id-MLDSA65-Ed25519-SHA512`:
   - Fixed RFC 10073 prefix: ASCII `CompositeAlgorithmSignatures2025` (32
     bytes, no terminator or length prefix).
   - Fixed RFC 10073 domain-separation label: ASCII
     `COMPSIG-MLDSA65-Ed25519-SHA512` (30 bytes, no terminator or length
     prefix).
   - Pre-hash function `PH`: SHA-512 (64-byte digest of the message `M`).
   - Message representative `M'`: `Prefix || Label || len(ctx) || ctx || PH(M)`,
     where `len(ctx)` is the single-byte unsigned length of `ctx` (`0x00` when
     `ctx` is empty).
   - ML-DSA-65 signs and verifies `M'` as pure ML-DSA-65 (not HashML-DSA) using
     `Label` as the ML-DSA context string. Ed25519 signs and verifies `M'` as
     pure Ed25519 (not Ed25519ph or Ed25519ctx).
2. **Application context (`ctx`).**
   - `ctx` is an octet string of length **0 through 255 bytes** inclusive,
     distinct from the ML-DSA / composite label.
   - There is **no** estate-wide default context string. Each consuming contract
     MUST fix and document its own exact `ctx` byte sequence (for example,
     binding the contract domain).
   - A context exceeding 255 bytes MUST be rejected as `invalid_proof`.
3. **Suite and profile binding.** Consuming contracts MUST bind the selected
   suite and signer profile to the verified signing input or a locally trusted
   fixed profile so a verifier cannot be steered onto a weaker or unintended
   suite.
4. **Both components MUST verify.** A verifier MUST verify **both** the
   ML-DSA-65 signature and the Ed25519 signature over `M'` using the respective
   slices of the composite public key. A verifier MUST NEVER accept a signature
   when only one component verifies.
5. **Classical Ed25519 strictness (`strict:v0`).** The Ed25519 component MUST
   satisfy all five rules below over the Edwards25519 prime field
   `p = 2^255 - 19` and prime subgroup order
   `L = 2^252 + 27742317777372353535851937790883648493`:
   - **Canonical scalar `S`:** `0 <= S < L` (little-endian 32-byte integer);
     `S >= L` MUST be rejected as `invalid_proof`.
   - **Canonical point encodings for `A` and `R`:** Both the 32-byte public key
     `A` and the 32-byte signature point `R` MUST decode to valid Edwards25519
     curve points with `y < p` and a canonical sign bit (non-canonical `y >= p`
     or non-canonical sign bit when `x == 0` MUST be rejected as
     `invalid_proof`).
   - **Reject small-order `A`:** Any public key `A` of order dividing 8
     (`[8]A == O`, all 8 torsion points) MUST be rejected as `invalid_proof`.
   - **Reject small-order `R`:** Any signature point `R` of order dividing 8
     (`[8]R == O`, all 8 torsion points) MUST be rejected as `invalid_proof`.
   - **Cofactorless verification equation:** Verify `[S]B == R + [k]A` where
     `k = SHA-512(R || A || M') mod L` (no cofactor multiplication by 8).
     Where independent verification drivers differ on any edge case, qualification
     evidence MUST record the difference explicitly.
6. **Component key isolation (no standalone reuse).** The ML-DSA-65 and Ed25519
   component keys belong strictly to one composite key pair and MUST NEVER be
   used standalone or in any other signature suite. A signature produced by
   signing with the component keys standalone and presented as a composite
   signature MUST be rejected as `invalid_proof`.

## 4. Security Limitation: Non-Strong-Unforgeability

As documented in RFC 10073, composite ML-DSA-65 + Ed25519 signatures are **not
strongly unforgeable**: a valid signature over a message may be transformed into
a distinct byte string that still verifies over the same message under the same
public key. Consumers MUST NOT treat raw signature bytes as a unique identifier,
deduplication key, or replay-protection token. Bind replay and deduplication to
signed content identifiers or canonical payload digests instead.

## 5. Verification Outcomes

Verifiers MUST distinguish two failure outcomes:

| Outcome             | Meaning                                                                                                                                                                                                                                          |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `unsupported_suite` | Unknown suite identifier, or a recognised suite not permitted by the receiver's local policy                                                                                                                                                     |
| `invalid_proof`     | Known, policy-accepted suite failing any length, Base64, prefix/label, context (`>255` bytes or mismatch), malformed ML-DSA encoding, non-canonical/small-order Ed25519 key or `R`, standalone-key substitution, or component verification check |

## 6. Admission in `approval-decision/v0` and `action-grant/v0`

`approval-decision/v0` (`approval-decision.schema.json`,
`policy-exception.schema.json`) and `action-grant/v0`
(`action-grant.schema.json`) admit this suite through a closed additive proof
arm and opt-in signer profile:

- Signer profile ID: `"machine-mldsa65-ed25519-sha512/v0"`
- Proof `kind`: `"machine_mldsa65_ed25519_sha512"` (`proof_machine_mldsa65_ed25519_sha512`)
- Required fields: `kind`, `key_id`, `signature_b64` (exact 4,500-char canonical
  padded standard Base64)
- Matching `proof_kind` enum value in `signer-profile-registry.schema.json`:
  `"machine_mldsa65_ed25519_sha512"`

Each admitting contract fixes its own message `M` (its existing `<domain>\n`
plus RFC 8785 canonical JSON signing input; non-normative ecosystem provider:
[`3leaps/canonprims`](https://github.com/3leaps/canonprims), see
[`docs/catalog/capabilities.md`](../catalog/capabilities.md)) and application context `ctx`:

| Contract record            | Message `M`                                        | Application context `ctx` (UTF-8 ASCII)  | Defining standard                                                |
| -------------------------- | -------------------------------------------------- | ---------------------------------------- | ---------------------------------------------------------------- |
| Portable approval decision | `"3leaps.approval-decision.v0\n" \|\| JCS(intent)` | `3leaps.approval-decision.v0` (27 bytes) | [`approval-decision-contract.md`](approval-decision-contract.md) |
| Signed policy exception    | `"3leaps.policy-exception.v0\n" \|\| JCS(payload)` | `3leaps.policy-exception.v0` (26 bytes)  | [`approval-decision-contract.md`](approval-decision-contract.md) |
| Action grant               | `"3leaps.action-grant.v0\n" \|\| JCS(payload)`     | `3leaps.action-grant.v0` (22 bytes)      | [`action-grant-contract.md`](action-grant-contract.md)           |

Receiver policy selects which signer profiles and suites are permitted from a
locally trusted registry and verifies that the profile's `proof_kind`,
`verification_profile_refs` (suite and key representation), and enrolled key
agree. A registry entry alone never admits a new wire `proof.kind`, and existing
adopters experience no default change.

> **Fixture note:** `schemas/approval-decision/v0/examples/approval-decision-machine-composite.json`
> carries 3,373 deterministic synthetic bytes for offline schema and control
> verification (`proof_model: "synthetic_offline_binding"`). It is **not** a
> cryptographically verifiable RFC 10073 signature vector and MUST NOT be used
> as a cryptographic test vector.

## 7. Required Negative Conformance Classes (Pending Pack)

Before this profile leaves `proposed`, the dual-oracle conformance pack MUST
include at minimum:

1. One component invalid, both ways (valid ML-DSA-65 + invalid Ed25519; invalid
   ML-DSA-65 + valid Ed25519).
2. Either component removed, or the two components swapped.
3. Wrong label, wrong prefix, wrong context, or over-long context (`>255`
   bytes).
4. Wrong lengths for the composite public key, composite signature, or either
   component.
5. Standalone signature produced by the same component keys presented as a
   composite signature.
6. Non-canonical or small-order Ed25519 public key or `R`.
7. Out-of-range or malformed ML-DSA-65 public key or signature encoding.
