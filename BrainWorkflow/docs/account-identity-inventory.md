# Positive-only account identity inventory (offline acceptance)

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
- Only explicit `type=REGULAR`, `stage=IS`, nonblank `regular.code`, and exact complete
  `build_settings` keys with checked setting types/values are accepted. The existing
  `simulation_identity_hash` is used unchanged. Extra server settings (e.g. `testPeriod`),
  missing fields or ambiguous types are unresolved, never filled in, stripped or coerced.
  This strict case is an offline contract test, not a claim that actual list rows have this
  exact schema. In particular no equivalence between server-added defaults and submitted
  settings is assumed.
- Local immutable lease/account binding, digest-checked receipt, atomic replacement and
  shared publication lock protect against accidental partial writes and concurrent compact
  history updates. A page is committed before merging its positive identities into
  `simulation_identity_history.json` schema 1. Old entries and all existing shared
  sent/unknown reservation evidence remain intact. A crash between page receipt and compact
  merge recovers the merge without fetching the page again. Independent task reservations
  recheck compact identities inside the same lock; the expensive existing local run scan
  remains outside the lock.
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
transport responses, not a real account. It covers exact positives, unresolved settings,
resume/recovery, drift/duplicate/partial pages, changed head, expiry/budget, timeout,
429/Retry-After, no redirects or auth replay, receipt tampering/links, preservation of
unknown reservations, and publication/reservation interleaving. No WQ request or Alpha
performance claim is made.
