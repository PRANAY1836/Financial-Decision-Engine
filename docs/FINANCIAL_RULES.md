# Financial Rules

> **Provenance:** Written in Milestone 1 from the frozen invariants quoted in the Milestone 1 task brief. The full Architecture v1.3 / v1.3.1 Addendum text was not in the repository. Sections marked *Pending transcription* must be filled from the frozen source, not invented.

## Milestone 1

No financial calculation logic exists; it is scheduled for Milestones 3–10.
The only money-related code is display formatting:

- `frontend/src/lib/formatters.ts` → `formatINR(amount)` uses
  `Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' })` with
  exactly two decimals, for example `125000.50 → ₹1,25,000.50`. It is display
  only and rejects non-finite input.

## Rules

*Pending transcription from frozen v1.3* (calculation, rounding and
precision rules; AT-xx references).
