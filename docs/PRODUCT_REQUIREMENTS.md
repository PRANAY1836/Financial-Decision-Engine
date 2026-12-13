# Product Requirements

> **Provenance:** Written in Milestone 1 from the frozen invariants quoted in the Milestone 1 task brief. The full Architecture v1.3 / v1.3.1 Addendum text was not in the repository. Sections marked *Pending transcription* must be filled from the frozen source, not invented.

## Product

**Financial Decision Engine: "Know before you spend."** A personal-finance
decision tool for users in India. Amounts are in Indian Rupees (INR) and
displayed in `en-IN` format (for example `₹1,25,000.50`).

## Milestones (from the M1 brief)

| Milestone | Scope | Status |
|-----------|-------|--------|
| M0 | Architecture v1.3 + v1.3.1 Audit Addendum, ADR-0001 to 0010 | Frozen 2026-12-13 |
| M1 | Repository foundation (this milestone) | Implemented; see [PROJECT_STATUS.md](PROJECT_STATUS.md) |
| M2 | Supabase Auth (JWKS), RLS, `SET LOCAL ROLE` middleware, first domain tables | Not started |
| M2–M6 | Domain tables (`user_profiles`, `accounts`, `balance_snapshots`, `transactions`, `transfers`, …) | Not started |
| M3–M10 | Financial calculation logic | Not started |
| M12 | Deployment (Vercel / Render / Supabase) | Not started |

## Functional requirements

*Pending transcription from frozen v1.3.* Acceptance tests AT-01 to AT-54 are
defined there. See [TEST_STRATEGY.md](TEST_STRATEGY.md) for their status.
