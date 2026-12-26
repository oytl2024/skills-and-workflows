# Observed simulation settings and controlled comparisons

## Evidence boundary

On 2026-12-26 a bounded, authenticated read-only verification returned
`GET /tutorial-pages/simulation-settings` and `OPTIONS /simulations` successfully.
The latter's `actions.POST.settings.children` supplied the following facts.
The tutorial's three REGULAR examples use `maxTrade`; examples are not a default
contract. No simulation was created to obtain this evidence.

| Setting | Observed creation metadata | Default |
| --- | --- | --- |
| maxPosition | optional, OFF / ON | unknown |
| maxTrade | optional, OFF / ON | unknown |
| simulationMode | optional, FULL / QUICK | FULL |
| testPeriod | optional duration string, P0Y0M0D through P6Y0M0D | unknown |
| visualization | required boolean | unknown |
| startDate / endDate | absent from creation settings schema; present in historical responses | unknown |

The exact applicability of all optional settings to REGULAR, the selectable
interior duration values, their economic effects and platform-side identity
equivalence are not established by this snapshot. The date fields' relation to
actual IS holdings/measurement remains unknown; use real metrics plus PNL date
evidence, not those strings. Reconfirm changed official metadata before
expanding the set of supported settings.

## Code path and limits

- `simulation_payload` and the SDK's REGULAR request path prevalidate the newly
  observed explicit enums, boolean and duration form/range. The duration check
  is necessary only, not proof that every accepted interior duration is a live
  selectable option. A source result with response date keys requires explicit
  reconciliation before reuse as a creation request. No setting is silently
  deleted, normalized, or filled with an unknown default. Invalid explicit
  settings stop the whole request before authentication/accounting/dispatch in
  the SDK. Existing legacy partial payload construction is not promoted to
  validated complete requests; the normal compiler already requires all twelve
  explicit settings and fixes visualization to false in the builder.
- At receipt verification, an explicit reported simulationMode must agree
  with the request, treating omitted request mode as the observed FULL default.
  A missing response field is not proof of FULL; the original submitted hash
  and complete returned settings hash remain independently preserved.
- Tree routing, incremental Scout parent comparison, and Repair comparison
  compare verified extra response controls exactly across arms, including
  their types, unknown keys and missing/present asymmetry. A control difference
  or one-sided evidence is inconclusive, never a branch preference, promotion
  or further evaluation grant. Explicitly conflicting mode prevents a receipt
  from verifying even if reported metric dates look complete. Legacy date-only
  pairs remain comparable under their existing policy, but do not establish
  equality of unobserved controls. Matching observed controls is not proof of
  hidden platform settings or independent out-of-sample performance.
- The account inventory still labels the twelve-key historical projection
  POSSIBLE, not exact; knowing one creation default does not establish all
  response defaults or the platform's identity rule. No prior source or
  reservation is rewritten.

Offline tests include a complete paired route with differing maxTrade, one-sided
testPeriod, equal reported controls, default FULL versus contrary QUICK,
reverse confirmation drift, conflicting maxPosition during Repair, and a
malformed member of a REGULAR batch blocked before auth or dispatch. All use
fictional source/test fixtures, not account records or actual backtests.
