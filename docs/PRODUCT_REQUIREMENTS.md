# Product Requirements

> **Provenance:** started in Milestone 1 from the frozen invariants quoted in that task brief. The full
> Architecture v1.3 / v1.3.1 Addendum text is not in this repository. Sections marked *Pending transcription*
> must be filled from the frozen source, not invented.

## Product

**Financial Decision Engine: "Know before you spend."** A personal-finance
decision tool for users in India. Amounts are in Indian Rupees (INR) and
displayed in `en-IN` format (for example `₹1,25,000.50`).

## Milestones

All twelve milestones are implemented, and the app is live on free hosting tiers. Commits, CI runs and open
items are in [PROJECT_STATUS.md](PROJECT_STATUS.md).

| Milestone | Scope | Status |
|-----------|-------|--------|
| M0 | Architecture v1.3 + v1.3.1 Audit Addendum, ADR-0001 to 0010 | Frozen 2026-12-13 |
| M1 | Repository foundation: API and frontend scaffolds, PostgreSQL roles, CI | Implemented |
| M2 | Supabase Auth with local JWT verification, user profile, row-level security | Implemented |
| M3 | Accounts, categories and balance snapshots | Implemented |
| M4 | Transactions, voiding, database-enforced transfers, snapshot decisions | Implemented |
| M5 | Budgets, recurring rules, scheduled occurrences, manual settlement | Implemented |
| M6 | Savings goals, planned allocations, CSV import | Implemented |
| M7 | Cash-flow curves, Safe-to-Spend, horizon cliff | Implemented |
| M8 | Purchase Impact Simulator (pay now, delay, EMI) and saved scenarios | Implemented |
| M9 | Early warning alerts | Implemented |
| M10 | Idempotency keys and append-only audit events | Implemented |
| M11 | Account deletion pipeline | Implemented; its worker is not running on the current hosting |
| M12 | Rate limiting, security headers, code splitting, acceptance suite AT-01 to AT-54 | Implemented |
| After M12 | Deployment (Vercel, Render, Supabase), redesign, light and dark themes | Live |

## Functional requirements

*Pending transcription from frozen v1.3*, which also defines acceptance tests AT-01 to AT-54. The repository's
54 acceptance tests follow the Milestone 12 brief and all pass, but they have not been compared with the frozen
text. See [TEST_STRATEGY.md](TEST_STRATEGY.md#acceptance-tests-at-01-to-at-54).

What the app does today is described in the [README](../README.md#features), and its calculation rules in
[FINANCIAL_RULES.md](FINANCIAL_RULES.md).
