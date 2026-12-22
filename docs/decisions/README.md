# Architecture Decision Records: frozen Milestone 0 register

Milestone 0 froze on 2026-12-13: Architecture v1.3, the Final v1.3.1 Audit
Addendum and ADR-0001 to ADR-0010. Numbers and topics below match the frozen
register exactly. Each ADR file records the register summary; the full
rationale lives in the frozen v1.3 / v1.3.1 documents.

The status below describes the code as of Milestone 12 (2026-12-23). The "Milestone 1 status" section inside
each ADR file is a historical note from the start of the project; this table replaces it.

| ADR | Topic | Status | Built in |
|-----|-------|--------|----------|
| [0001](ADR-0001.md) | Snapshots & Overrides | **Implemented** | M3 (snapshots), M4 (decisions), M7 (projection) |
| [0002](ADR-0002.md) | Same-Day Ordering | **Implemented** | M7 |
| [0003](ADR-0003.md) | Horizon & 372d Cliff | **Implemented** | M7 |
| [0004](ADR-0004.md) | Income Certainty & Pending Asymmetry | **Implemented** | M5 (certainty), M7 (projection) |
| [0005](ADR-0005.md) | Overdue, Freshness & Recurrence | **Implemented.** Monthly dates follow `start_date`; there is no separate `day_of_month` field | M3 (freshness), M5 (recurrence), M7 (overdue rollover) |
| [0006](ADR-0006.md) | Dual Savings Curves, Refunds & DB-Enforced Transfers | **Mostly implemented.** `EARMARK` is the only allocation mode; `EXTERNAL_TRANSFER` is not built | M4 (transfers), M6 (earmarks), M7 (curves) |
| [0007](ADR-0007.md) | Supabase Auth, Composite FKs & RLS | **Implemented** | M1 (roles), M2 (auth, RLS), M3 onwards (composite FKs) |
| [0008](ADR-0008.md) | Hosting & Backups | **Partly in place.** Live on free tiers. No scheduled backup is defined, and paid plans are still required before outside users | Post-M12 |
| [0009](ADR-0009.md) | Reconciliation, Voiding, Idempotency & Account Deletion | **Implemented.** The deletion worker is not running on the current hosting | M4 (voiding), M5 (reconciliation), M10 (idempotency, audit), M11 (deletion) |
| [0010](ADR-0010.md) | EMI Horizon Separation & `NO_COST_EMI` | **Mostly implemented.** `NO_COST_EMI` uses the upfront-discount method; `ZERO_INTEREST_SPLIT` is not a separate option. GST is opt-in at a fixed 18% | M8 |

These statuses compare the code with the summaries in this folder. The frozen v1.3 / v1.3.1 documents are not in
this repository, so details that exist only there are unconfirmed. See the open items in
[PROJECT_STATUS.md](../PROJECT_STATUS.md).

Foundation invariants that are not ADRs (the modular monolith stack,
PostgreSQL 16 only, `/api/v1` and the error envelope, Alembic on
`DIRECT_DATABASE_URL`, no committed secrets, strict CORS) come from
Architecture v1.3 and are recorded in [../ARCHITECTURE.md](../ARCHITECTURE.md)
and [../SECURITY_PRIVACY.md](../SECURITY_PRIVACY.md).
