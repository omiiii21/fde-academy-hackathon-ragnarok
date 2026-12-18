# Caller context is not authentication

**What `/ask` does today.** The benchmark contract ([hackathon/API.md](../../hackathon/API.md)) sends the caller in the request body, `{"id": "CU-10421", "role": "customer"}`, and says to treat the user as already signed in. [`app/auth.py`](../../app/auth.py) **validates** that context:

- `role` must be `customer`, `claims_executive` or `claims_manager`.
- A customer ID must look like `CU-<digits>`. A staff ID must look like `ST-<digits>` and exist in the staff register with the **same** role. If not, the request is refused (fail closed) without saying why.
- After validation, every grant is enforced in code. Customers see their own rows. A verified written grant can expose only a named claim’s status under manual 9.5–9.6. Executives get masked contact fields and no fraud flags. Nobody can approve, change or write anything, and the database connection is read-only three ways.

**Portal records.** The signed session supplies the account ID for self-service claims and vehicles. Chat restricts vehicle lookups to the owner and permits staff to read intake status fields. These records live in `PORTAL_STATE_DB` and remain separate from any linked starter portfolio. Set a persistent path on a Railway volume and a stable `PORTAL_SESSION_SECRET` for continuity across redeploys. Seeded accounts permit passwordless demo access.

**What it does not do.** Nothing proves the caller is who the body says. Anyone who can reach `/ask` can type any customer ID and read that customer's claims. The harness role claim is a test fixture, **not production authentication**, and the staff-register check only catches inconsistent claims, not impostors.

**Before any real deployment**, replace the body's `user` with an identity the server derives itself:

1. Authenticate at the edge (OIDC/SAML for staff; customer login or a signed session for customers). Take `id` and `role` from verified token claims, never from the request body.
2. Keep [`authorize()`](../../app/auth.py) and `ScopedReader` as they are. They already take a `Caller`, so only its source changes.
3. Bind conversation memory to the authenticated subject, not a client-supplied `conversation_id` alone. It is already keyed by `(conversation_id, caller id)`.
4. Add rate limits and audit logs for refusals (route and outcome only, as now: no question text, IDs or contacts).

Until then, deploy only where the benchmark contract applies, and say so in the README.
