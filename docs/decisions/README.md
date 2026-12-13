# Architecture Decision Records: frozen Milestone 0 register

Milestone 0 froze on 2026-12-13: Architecture v1.3, the Final v1.3.1 Audit
Addendum and ADR-0001 to ADR-0010. Numbers and topics below match the frozen
register exactly. Each ADR file records the register summary; the full
rationale lives in the frozen v1.3 / v1.3.1 documents.

| ADR | Topic | M1 status |
|-----|-------|-----------|
| [0001](ADR-0001.md) | Snapshots & Overrides | Not implemented |
| [0002](ADR-0002.md) | Same-Day Ordering | Not implemented |
| [0003](ADR-0003.md) | Horizon & 372d Cliff | Not implemented |
| [0004](ADR-0004.md) | Income Certainty & Pending Asymmetry | Not implemented |
| [0005](ADR-0005.md) | Overdue, Freshness & Recurrence | Not implemented |
| [0006](ADR-0006.md) | Dual Savings Curves, Refunds & DB-Enforced Transfers | `fde_integrity_validator` role only |
| [0007](ADR-0007.md) | Supabase Auth, Composite FKs & RLS | Bootstrap: `app` schema, 7 roles, non-inheriting `fde_rls_user` membership |
| [0008](ADR-0008.md) | Hosting & Backups | Not implemented |
| [0009](ADR-0009.md) | Reconciliation, Voiding, Idempotency & Account Deletion | Deletion roles only |
| [0010](ADR-0010.md) | EMI Horizon Separation & `NO_COST_EMI` | Not implemented |

Foundation invariants that are not ADRs (the modular monolith stack,
PostgreSQL 16 only, `/api/v1` and the error envelope, Alembic on
`DIRECT_DATABASE_URL`, no committed secrets, strict CORS) come from
Architecture v1.3 and are recorded in [../ARCHITECTURE.md](../ARCHITECTURE.md)
and [../SECURITY_PRIVACY.md](../SECURITY_PRIVACY.md).
