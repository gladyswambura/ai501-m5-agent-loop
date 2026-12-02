"""Load test. Guard + tools + audit log under a steady arrival rate.

Latency is measured from the moment the item is sent to the moment it is finished
(including waiting in the queue and retries). Checks after every run:
  lost       = allowed transfers that have no record in the ledger
  duplicated = ledger transfers beyond the number of allowed transfers (must be 0)
  money      = total before and after must be equal
"""
import os
import queue
import sys
import threading
import time

from agentloop.guard import GuardConfig
from agentloop.runner import World
from agentloop.stats import percentile

SECONDS = 3
WORKERS = 8
AGENTS = 20


def run(rate, fail_rate, audit_path="data/bench_audit.log"):
    os.makedirs("data", exist_ok=True)
    config = GuardConfig(step_budget=10 ** 9, total_cap=10 ** 9)
    world = World(seed=7, n_agents=AGENTS, config=config, fail_rate=fail_rate, audit_path=audit_path,
                  sync_every=1000, sleep=time.sleep, shared_executor=True, start_balance=10 ** 9)
    total = rate * SECONDS
    q, latencies, errors, max_depth = queue.Queue(), [], [], [0]
    allowed_sends = []

    def worker():
        while True:
            item = q.get()
            if item is None:
                return
            agent, step, sent = item
            try:
                decision, result = world.step(agent, step)
                if decision.allowed and world.policies[agent].propose(step)["tool"] == "send_money":
                    allowed_sends.append(f"a{agent}-s{step}")
            except Exception as e:                # must stay empty
                errors.append(repr(e))
            latencies.append(time.perf_counter() - sent)

    threads = [threading.Thread(target=worker) for _ in range(WORKERS)]
    for t in threads:
        t.start()
    begin = time.perf_counter()
    worst_lag = 0.0
    for i in range(total):
        planned = begin + i / rate
        wait = planned - time.perf_counter()
        if wait > 0.002:
            time.sleep(wait)
        now = time.perf_counter()
        worst_lag = max(worst_lag, now - planned)
        max_depth[0] = max(max_depth[0], q.qsize())
        q.put((i % AGENTS, i // AGENTS, now))
    for _ in threads:
        q.put(None)
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - begin
    world.audit.close()
    ex = world.executors[0]
    lost = sum(1 for k in allowed_sends if world.ledger.lookup(k) is None)
    duplicated = world.ledger.applied - len({k for k in allowed_sends if (world.ledger.lookup(k) or {}).get("status") == "ok"})
    world.ledger.check_invariants()
    row = {"fail": fail_rate, "target": rate, "achieved": total / elapsed, "n": total,
           **{f"p{p}": percentile(latencies, p) * 1000 for p in (50, 90, 99, 99.9)},
           "lost": lost, "duplicated": duplicated, "errors": len(errors), "sends": len(allowed_sends),
           "calls": ex.calls, "failed_tries": ex.failed_tries, "gave_up": ex.gave_up,
           "reconciled": ex.reconciled, "lag_ms": worst_lag * 1000, "depth": max_depth[0]}
    print(f"drop={fail_rate:.0%} target={rate}/s achieved={row['achieved']:.0f}/s "
          f"P50={row['p50']:.2f} P90={row['p90']:.2f} P99={row['p99']:.2f} P99.9={row['p99.9']:.2f} ms  "
          f"lost={lost} duplicated={duplicated} errors={len(errors)}  failed_tries/call="
          f"{ex.failed_tries / max(1, ex.calls):.3f} gave_up={ex.gave_up} worst_send_lag={row['lag_ms']:.0f}ms "
          f"max_queue={max_depth[0]}", flush=True)
    return row


if __name__ == "__main__":
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    for r in range(rounds):
        print(f"--- round {r + 1}")
        for fail in (0.0, 0.3):
            for rate in (1000, 10000):
                run(rate, fail)
