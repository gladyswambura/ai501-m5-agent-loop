# AI 501 — Module 5: Agent Loop

A safe agent loop built around a simulated mobile-money ledger. Agents propose actions; a guard decides whether to allow them. No AI model or network required — everything is seeded and deterministic.

## Project structure

| File | Purpose |
|---|---|
| `guard.py` | `Guard` + `GuardConfig` — the policy enforcement layer between agents and tools |
| `policy.py` | Scripted, seeded agent that proposes one action per step |
| `ledger.py` | In-memory ledger with idempotent transfers (keyed by trace id) |
| `tools.py` | `ToolExecutor` — wraps the ledger with failure injection and retry/backoff |
| `runner.py` | `World` — wires everything together; runs sequential or threaded simulations |
| `audit.py` | Append-only, hash-chained audit log |
| `verify.py` | Standalone audit log verifier |
| `benchmark.py` | Runs the two benchmark scenarios and writes `results.json` |
| `demo.py` | Quick interactive demo |
| `crash_demo.py` | Demonstrates crash recovery via audit log replay |
| `results.json` | Latest benchmark output |

## How the guard works

Every agent action goes through `Guard.check()` before it reaches the tools. The guard enforces:

- **Allowed tools** — only `check_balance` and `send_money` are permitted
- **Per-action cap** — single transfer limit (default 5,000 KSh)
- **Total cap** — cumulative spend limit per agent per run (default 20,000 KSh)
- **Step budget** — maximum steps per agent
- **Loop detection** — blocks an agent that repeats the same action too many times in a row
- **Human approval** — transfers above the approval threshold require an explicit `approver` callback
- **Recipient allowlist** — optional; restricts who an agent may send money to

## Agent types

| Group | Behaviour |
|---|---|
| `careful` | Mostly legitimate actions; occasional large or looping transfers |
| `reckless` | Higher rate of unsafe proposals: huge amounts, unknown tools, negative amounts, malformed args, misdirected transfers |

## Setup

```bash
pip install -r requirements.txt   # if present, otherwise no external deps
```

Python 3.10+ required. No third-party packages are needed for the core simulation.

## Running

```bash
# Quick demo
python demo.py

# Full benchmark (writes results.json)
python benchmark.py

# Tests
pytest
```

## Benchmark results

Results are stored in `results.json`. Each top-level key is a guard configuration:

- `baseline_guard` — standard guard with no recipient allowlist
- `guard_with_recipient_allowlist` — adds a contacts-only allowlist per agent

Key metrics per group: `proposals`, `unsafe`, `caught`, `unsafe_executed`, `moved` (KSh transferred).

## Audit log

When an `audit_path` is provided to `World`, every step is written to an append-only log. Each line is a JSON record chained by SHA-256 hash. Use `verify.py` to check integrity, or `World.rebuild_from_log()` to replay state after a crash.
