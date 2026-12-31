# Company OS pilot

A local, reversible first slice of a multi-company operating layer. It takes a lead from
intake through research, draft, independent review, human approval, simulated delivery and
follow-up scheduling, and gives the owner one dashboard across companies.

**Synthetic records only.** No paid calls, no real messages, no account creation, no public
deployment. The outbox is simulated and every connector is a fixture.

This directory is a separate project. It does not modify Hermes Agent, its default profile
or its scheduled jobs. It uses only the Python 3.11+ standard library.

## Commands

| Command | What it does |
|---|---|
| `./cos start` | Seeds fixtures if missing and serves the dashboard at `http://127.0.0.1:8787/?token=tok-hammad` |
| `./cos test` | Runs the 12 acceptance scenarios three times each from clean fixtures, plus 4 product tests |
| `./cos reset` | Deletes `data/` and rebuilds the two fictitious companies |
| `./cos report` | Reruns everything and regenerates `RESULTS.md` |

The tokens (`tok-hammad`, `tok-north-manager`, `tok-north-ops`, `tok-harbor-manager`,
`tok-harbor-ops`) are fixed synthetic values for local use. They are not credentials.

## What is enforced in code, outside any model

- **Company scope** comes from the authenticated membership. Each company has its own
  database, file tree, outbox, export and backup. A wrong company and a missing company
  return the same "not found".
- **Tools** are allowed per role. An agent's company comes from its membership, never from
  its arguments. A connector owned by another company is refused before it runs, and logged.
- **No agent can send.** Delivery happens only after a human approval. The simulated outbox
  re-checks the exact recipient, content, company and expiry; changing any of them
  invalidates the approval.
- **Authority.** Claude (operational review) approves email. Only Hammad authorizes
  agreements, invoices, spending, payments, new accounts and publishing demos. Agents and
  a draft's own author cannot approve. The table is a code constant.
- **Idempotency.** One unique key per company, source event and action. Uncertain
  deliveries are reconciled against the outbox before any retry.
- **Limits.** Three model attempts then one blocker with the cause; a per-job model-call
  budget; escalation to the right manager after four hours; no paid provider can be
  configured and errors never fall through to another provider.
- **"Sent" means an outbox receipt.** Approved drafts and agent statements do not move the
  counter. Inferred outcomes are kept out of confirmed totals.
- **Skills** are versioned per company. A change is activated only after it beats the old
  version on held-out cases with no regression, is approved by a human, and can be rolled back.

## Layout

| File | Role |
|---|---|
| `cos_app/control.py` | Companies, members, memberships, tokens, connector registry, access log, authority table |
| `cos_app/company.py` | Per-company store, search, export, backup |
| `cos_app/workflow.py` | The engine: steps, retries, blockers, approvals, delivery, recovery, escalation |
| `cos_app/tools.py` | Tool gateway and role allowlists |
| `cos_app/outbox.py` | Simulated outbox with approval binding and receipts |
| `cos_app/models.py` | Mock model, Ollama client, router that fails closed |
| `cos_app/skills.py` | Corrections, proposals, evaluation, activation, rollback |
| `cos_app/app.py` | Authenticated facade, company template, synthetic fixtures |
| `cos_app/server.py` | Dashboard and JSON API on 127.0.0.1 |
| `cos_app/scenarios.py` | The 12 acceptance scenarios |
| `cos_app/compare.py` | Single agent vs coordinated workflow harness |
| `cos_app/hermes_runner.py` | Read-only probe of the local Hermes install in a separate test home |

## Known gaps

1. **No real model has run.** Ollama is not installed here and model downloads are not
   reachable, so every result uses the deterministic mock model. The Ollama client and the
   Hermes probe exist but are untested against a live model.
2. **Paperclip is not integrated.** Tasks, costs and approvals live in this project's own
   tables. Paperclip and its `hermes_local` / `hermes_gateway` adapters were located and
   pinned in `MANIFEST.md` but not installed or run.
3. **Hermes does not execute the roles yet.** The three roles run through the engine and the
   mock model. The smoke test "a job reaches Hermes, calls a fixture tool, returns evidence
   and updates the task" is blocked on a local model.
4. **Isolation is logical, not OS-level.** Companies have separate databases and file trees
   but share one process and one OS user. Separate workers, credentials and host-execution
   boundaries per customer are not built.
5. **The comparison is structural.** With a mock model it shows what the review step
   changes, not how a real model behaves. Owner review minutes are not measured.
6. **The 12 scenarios are disclosed regression checks.** No separately generated held-out
   set exists yet beyond the small reporting-skill cases.
7. **Follow-up stops at scheduling.** The follow-up task becomes due; drafting the follow-up
   message is not built.
8. **Not built:** Hindsight, self-evolution, adapter training, Chatwoot, Postiz, OpenHands,
   Square, real email, social accounts, and the 24-role organization. None is recommended
   until a live comparison shows a benefit.
9. Tokens are passed in the URL for convenience on localhost. That is not acceptable beyond
   a local pilot.

## Upgrade path

- Versions and licenses are pinned in `MANIFEST.md`. To move Hermes, update the checkout,
  rerun `./cos test` and `./cos report`, and compare `RESULTS.md` before and after.
- To try a local model: install Ollama, pull one model, and pass
  `OllamaModel("<model>")` to `App(model=...)`. Keep mock and live results in separate reports.
- Model licenses must be reviewed separately from the code licenses listed in the manifest.

## Rollback

- Remove all pilot data: `./cos reset` (or delete `data/`).
- Remove the pilot entirely: delete the `company-os/` directory. Nothing outside it was changed.
- The Hermes probe writes only to `data/hermes-test-home/`; the default Hermes profile is untouched.
- Roll back a skill change inside one company with `skills.rollback(store, name)`.
