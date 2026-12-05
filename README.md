# TradeOS

**An AI-native operating system for an import trading business. Agents draft. Humans approve. The ledger stays exact.**

[![CI](https://github.com/simonsy1109-cpu/tradeos-core-preview/actions/workflows/ci.yml/badge.svg)](https://github.com/simonsy1109-cpu/tradeos-core-preview/actions/workflows/ci.yml)
&nbsp;**[▶ Try the interactive UI prototype](https://simonsy1109-cpu.github.io/tradeos-core-preview/web-preview/)** · synthetic data · [中文版](https://simonsy1109-cpu.github.io/tradeos-core-preview/web-preview/index.zh.html)

![TradeOS workbench, "Today" view](docs/img/workbench-dark.jpg)

<sub>The "Today" view: 13 items waiting on someone, sorted by risk and due date; the single most urgent next step; cash across bank accounts, mobile money and the office safe; goods in transit and shipments arriving at port. Every number is synthetic; LCY stands for the local currency.</sub>

---

## What it does

TradeOS runs a trading company that buys from overseas suppliers and sells locally: purchase orders and supplier deposits, shipments and their documents, freight, customs and clearing costs rolled into the true landed cost of each item, inventory and receiving, sales, and a multi-currency general ledger. One system, one source of truth, with AI agents doing clerical work under human control.

## The core idea: agents propose, humans post

AI agents in TradeOS never write to the books. They work through the same typed command contracts as the UI, and the strongest thing they are allowed to do is submit a proposal that a person approves. The AI module is being built now, in Stage 2; the contracts in this repo define how it works.

```mermaid
sequenceDiagram
    autonumber
    participant A as AI agent
    participant K as TradeOS kernel
    participant H as Human approver
    A->>K: claim_ai_task
    K-->>A: lease
    A->>K: get_task_context
    K-->>A: ContextPacket (frozen, hashed, redacted, expires)
    A->>K: submit_action_proposal (bound to context hash, with evidence + unknowns)
    K->>H: proposal for review
    H->>K: accept_proposal (proposal hash + re-authentication)
    Note over K: runs as an ordinary command<br/>and writes an audit receipt
    A->>K: save_run_summary (outcome, unresolved items, next actions)
```

What that buys, as specified in [`contracts/`](contracts/):

- **Agents only see a frozen snapshot.** A [`ContextPacket`](contracts/schemas/context_packet.schema.json) carries a content hash, an expiry time, a data classification (L0–L3), a redaction log, and the list of actions allowed for this task.
- **Agents can only draft.** [`ActionProposal`](contracts/schemas/action_proposal.schema.json) actions are an allow-list of nine: draft a quote, create a lead, log an interaction, request a purchase, capture a supplier quote, submit a document extraction, estimate landed cost, write a management note, open a claim. Nothing posts a journal, moves stock or pays anyone.
- **Every proposal shows its work.** It must cite evidence, list what the agent doesn't know, and give a rationale. It carries the hash of the exact context it was based on, so the reviewer knows what data the agent saw.
- **Approval is deliberate.** Accepting requires the proposal's hash and a re-authentication proof.
- **One path for humans and agents.** UI actions and agent actions go through the same [`CommandEnvelope`](contracts/schemas/command_envelope.schema.json) (112 named commands) with the same validation, version checks and receipts. Agents get no back door.
- **Model-agnostic.** The contracts are plain JSON Schema plus an MCP-style response envelope, so any model that can call tools and return structured JSON can act as the proposer.

## What's in this repository

The full system lives in a private repository (production ledger, tax adapters, supplier data, pricing rules). This is a public slice, safe to share:

| Path | What it is |
|---|---|
| [`contracts/`](contracts/) | 18 JSON Schema (Draft 2020-12) contracts: the command envelope, MCP response and error shapes, context packet, action proposal, receipts, and the Stage 2 commands for sales, AI tasks and report snapshots |
| [`server/apps/analytics/`](server/apps/analytics/) | Django app that publishes immutable financial report snapshots. PostgreSQL triggers block any `UPDATE` or `DELETE` on a published snapshot, and publication runs through locked-down `SECURITY DEFINER` functions |
| [`web-preview/`](web-preview/) | Single-file interactive prototype of the workbench UI. Filter the queue, click a row for its note, switch light/dark, and use **Demo controls** at the bottom right to switch between founder, bookkeeper and warehouse roles and see what each one is allowed to touch. [Open it live](https://simonsy1109-cpu.github.io/tradeos-core-preview/web-preview/) · `index.zh.html` is the original Chinese version |
| [`tests/`](tests/) | Static checks run in CI: every contract parses, required Stage 2 contracts exist, the immutability and `SECURITY DEFINER` SQL is present, Python parses cleanly, preview assets exist |

**Honest scope:** the server code imports platform modules (authorization, command runner) that stay private, so it is here to be read, not run on its own. The tests are static checks, not database integration tests.

<details>
<summary><b>Engineering details</b></summary>

- **Stack:** Python 3.12, Django 5.2 as a modular monolith (no business logic in views or signals), one PostgreSQL 18 database as the source of truth.
- **Money:** fixed-point everywhere: `NUMERIC(24,6)` amounts, `NUMERIC(24,8)` unit costs, `NUMERIC(24,12)` FX rates.
- **Immutability in the database, not just the app:** `BEFORE UPDATE OR DELETE` triggers raise `POSTED_RECORD_IMMUTABLE` on published snapshots; corrections are new records that supersede old ones.
- **Commands:** every write is a command with an idempotency key, optimistic version checks (`expected_versions`) and an operation receipt. If a commit's outcome is unknown, the API says so explicitly (`RESULT_UNKNOWN`) and the client retries with the same command ID.
- **Roadmap:** Stage 1 covers procurement, inbound shipments, landed cost, inventory, approvals and the ledger. Stage 2, which these contracts specify, adds sales (inquiry → quote → credit check → order → partial dispatch), daily report snapshots, and the AI task/proposal module.

</details>

| Light theme | Mobile |
|:---:|:---:|
| ![Light theme](docs/img/workbench-light.jpg) | <img src="docs/img/workbench-mobile.jpg" alt="Mobile layout" width="280"> |

## Run the checks

```bash
python3 -m unittest discover -s tests -v
```

No dependencies beyond the Python standard library.

## How it's built

Most of TradeOS is implemented by AI coding agents working from written specifications. Every merge is reviewed and approved by a human.
