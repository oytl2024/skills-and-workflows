# Account identity inventory: exact and possible exclusions (offline acceptance)

## Why

The existing candidate scan is for quality triage: each list page leads to individual Alpha
checks. Dedup only needs previously observed simulation identities, not Sharpe, checks, PNL
or correlation. Keep these concerns separate.

The new `wqb.account_identity_inventory.advance_inventory` is a standalone, opt-in
maintenance primitive, not part of Start, Scout, Repair or automatic execution. It requires
a single-account canonical runs root, an already authenticated `WQBClient` with its usual
username/password session binding, and an explicit immutable generation, page limit (1–50),
total list request ceiling (1–200, including the final head check), and epoch expiry (at most
24 hours ahead). Authenticate separately under the operator's authorized budget; this
primitive never authenticates, checks, submits, or fetches detail/PNL. Run it only during an
authorized maintenance window without competing live requests. Actual account identity,
permission and list schema must be verified separately before use; the local username digest
binds the session principal, not a server-attested account ID.

## Mechanism

- One SDK GET at most per call, using the existing
  `/users/self/alphas?stage=IS&limit=L&offset=O` list route, no redirects, retries or hidden
  reauthentication. The lease's remaining time reduces the SDK request timeout (the SDK
  timeout is not a guaranteed total wall-clock deadline for a streaming transport).
  No new request begins on an expired/exhausted lease. The attempt is committed before I/O;
  an uncertain attempt is terminal for that generation, including process interruption.
- Successful pages are validated for count, offset, expected length and unique Alpha IDs.
  Each retains the response digest, exact source identity evidence or an unresolved reason,
  and page identity fingerprint. On restart the next page follows the committed prefix.
  A final head re-read checks for visible changes; drift, duplicate ID, incomplete page,
  malformed response or changed head stops the inventory instead of asserting coverage.
- Explicit `type=REGULAR`, `stage=IS`, nonblank `regular.code` and all exact local
  `build_settings` keys with checked setting types/values are required for matching. The
  existing `simulation_identity_hash` is unchanged. An exact key set contributes an
  exact identity. A historical row with additional keys (such as start/end dates,
  maxPosition, maxTrade, simulationMode or testPeriod) retains its original full settings,
  original source digest and extra key names in its private receipt. It additionally
  contributes a **possible duplicate** hash of code and the validated 12-key projection.
  It does not contribute an exact identity. Mixed presence/absence of extra parameters
  is not a licensed default or a claim of equality; their true semantic impact remains
  unresolved. Missing required fields, ambiguous types or invalid settings remain
  unmatchable, never imputed. Projection is only a conservative candidate exclusion on
  the exact current local settings values and expression hash, not a semantic-equivalence
  oracle (e.g. differently rendered expressions or differently typed numeric settings
  may still need authoritative reconciliation).
- Local immutable lease/account binding, digest-checked receipt, atomic replacement and
  shared publication lock protect against accidental partial writes and concurrent compact
  history updates. A page is committed before merging its exact identities into the
  original `identities` array and possible matches into separately digested optional
  `possible_identities` in `simulation_identity_history.json` schema 1. Old exact
  receipts and lists remain valid; legacy unresolved rows without retained source data
  cannot be retroactively projected. Both sets are exclusion inputs, never substitutes
  for measured evidence or proof of full account coverage. Existing sent/unknown
  reservation evidence remains intact. A crash between page receipt and compact merge
  recovers the merge without fetching the page again. Independent task reservations
  recheck both compact lists inside the same lock; the expensive existing run scan
  remains outside the lock. A potential match produces a complete-draft diagnostic
  and cannot authorize either arm of a new submission pair. An independently verified
  reusable parent measurement is not itself a fresh POST. More precise equivalence
  or permission for a genuinely distinct variant needs separate evidence.
- The account's existing shared cooldown is checked; 429 updates its usual cooldown
  state, and other Retry-After responses stop the scan with a persisted wait. There is no
  automatic renewal, new generation, or network replay.

## Limits and acceptance

`observed_is_end` means the count/pages/head observed in that generation matched, not a
stable server snapshot. The result always sets `account_complete=false` and
`absence_proven=false`. It cannot establish all-account absence, deleted/OOS/unlisted or
in-flight Alpha coverage, or exact equivalence to settings not explicitly returned. An
unresolved row is not evidence of novelty. Even an unchanged count/head cannot exclude
reordering or edits elsewhere. Before any live trial, validate the actual list row
contract, scope and authoritative dedup mechanism; do not automatically page the entire
account. The primitive itself confers no backtest or submission authority.

All receipts and the compact history stay in the private ignored `runs/` tree, including
expression/settings evidence and the local principal digest. Do not upload or commit them.
Only fictional fixtures and source are suitable for repository sync.

Offline tests: `test_account_identity_inventory.py` drives the actual SDK with fictional
transport responses, not a real account. It covers exact matches, possible projections,
source digest mismatch, early complete-draft diagnostics, atomic pair refusal, unchanged
reservation ledger, publication races, unresolved settings,
resume/recovery, drift/duplicate/partial pages, changed head, expiry/budget, timeout,
429/Retry-After, no redirects or auth replay, receipt tampering/links, preservation of
unknown reservations, and publication/reservation interleaving. The test itself makes no WQ request or
Alpha performance claim.

### Observed creation settings (2026-12-26)

See [simulation settings contract](simulation-settings-contract.md). The
official creation metadata confirms omitted simulationMode defaults to FULL,
but does not establish all omitted/returned controls or account identity
equivalence. Extra-setting inventory rows remain possible matches only; neither
the raw historical identity nor the existing local hash is rewritten.
