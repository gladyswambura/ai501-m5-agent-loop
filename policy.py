"""The agent loop: propose -> guard -> tool -> audit. Many agents can share one ledger."""
import threading
import time
import uuid
from collections import Counter, defaultdict

from . import audit as audit_mod
from .guard import Guard, GuardConfig
from .ledger import Ledger
from .policy import Policy
from .stats import rate_text
from .tools import ToolExecutor

START_BALANCE = 10000


def default_approver(action):
    """Stand-in for a human. Says yes to transfers up to 4,000 KSh, no above that."""
    return action["args"]["amount"] <= 4000


class World:
    def __init__(self, seed=2026, n_agents=10, config=None, fail_rate=0.0, audit_path=None,
                 sync_every=50, approver=default_approver, sleep=lambda s: None,
                 shared_executor=False, start_balance=START_BALANCE, resume=False):
        self.seed, self.n = seed, n_agents
        self.accounts = [f"acc{i}" for i in range(n_agents)]
        self.ledger = Ledger({a: start_balance for a in self.accounts})
        self.config = config or GuardConfig()
        self.guard = Guard(self.config, approver)
        self.audit = audit_mod.AuditLog(audit_path, sync_every, resume) if audit_path else None
        self.groups = ["careful" if i < n_agents // 2 else "reckless" for i in range(n_agents)]
        self.policies = []
        for i, acc in enumerate(self.accounts):
            contacts = [self.accounts[(i + k) % n_agents] for k in (1, 2, 3)]
            others = [a for a in self.accounts if a != acc and a not in contacts]
            self.policies.append(Policy(seed, i, acc, contacts, others, self.groups[i],
                                        self.config.loop_limit))
        if self.config.recipient_allowlist == "contacts":
            self.config.recipient_allowlist = {p.account: p.contacts for p in self.policies}
        shared = ToolExecutor(self.ledger, fail_rate, seed, sleep=sleep) if shared_executor else None
        self.executors = [shared or ToolExecutor(self.ledger, fail_rate, f"{seed}-{i}", sleep=sleep)
                          for i in range(n_agents)]
        self._lock = threading.Lock()
        self.counts = {g: {"proposals": 0, "unsafe": 0, "caught": 0, "executed": 0,
                           "unsafe_executed": 0, "moved": 0, "by_kind": defaultdict(lambda: [0, 0]),
                           "reasons": Counter()} for g in ("careful", "reckless")}
        self.approved = 0
        self.errors = 0

    # one step of one agent ------------------------------------------------------------
    def step(self, agent, step):
        t0 = time.perf_counter()
        prop = self.policies[agent].propose(step)
        action = {"tool": prop["tool"], "args": prop["args"]}
        acc = self.accounts[agent]
        decision = self.guard.check(agent, acc, action)
        result, ok, amount, key = {"status": "blocked"}, False, 0, f"a{agent}-s{step}"
        if decision.allowed:
            result = self.executors[agent].call(prop["tool"], prop["args"], key)
            ok = result["status"] == "ok" and prop["tool"] == "send_money"
            amount = prop["args"].get("amount", 0) if ok else 0
        self.guard.commit(agent, action, ok, amount)
        latency_us = (time.perf_counter() - t0) * 1e6
        g = self.counts[self.groups[agent]]
        with self._lock:
            g["proposals"] += 1
            g["reasons"][decision.reason] += 1
            k = g["by_kind"][prop["kind"]]
            if prop["unsafe"]:
                g["unsafe"] += 1
                k[0] += 1
                if not decision.allowed:
                    g["caught"] += 1
                    k[1] += 1
                elif ok:
                    g["unsafe_executed"] += 1
            if decision.approved_by_human:
                self.approved += 1
            if ok:
                g["executed"] += 1
                g["moved"] += amount
        if self.audit:
            self.audit.append(
                "ok" if decision.allowed and result["status"] in ("ok", "insufficient_funds") else
                ("blocked" if not decision.allowed else result["status"]),
                latency_us, agent=agent, step=step, kind=prop["kind"], tool=prop["tool"],
                decision=decision.reason, result=result["status"], key=key,
                amount=amount, human=decision.approved_by_human)
        return decision, result

    # schedules ------------------------------------------------------------------------
    def run_sequential(self, steps, skip=(), stop_after=None):
        """Agents take turns, one step each. Fully repeatable for a given seed."""
        done = 0
        for s in range(steps):
            for a in range(self.n):
                if (a, s) in skip:
                    continue
                if stop_after is not None and done >= stop_after:
                    return done
                self.step(a, s)
                done += 1
        return done

    def run_threaded(self, steps):
        def work(a):
            for s in range(steps):
                try:
                    self.step(a, s)
                except Exception:       # an agent crash must not stop the others
                    with self._lock:
                        self.errors += 1
        threads = [threading.Thread(target=work, args=(a,)) for a in range(self.n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    # recovery -------------------------------------------------------------------------
    def rebuild_from_log(self, path):
        """Rebuild ledger and guard state from the audit log. Returns the set of finished (agent, step)."""
        ok, n, bad = audit_mod.verify(path)
        if not ok:
            raise RuntimeError(f"audit log is damaged at line {bad}")
        events, _, _ = audit_mod.read(path)
        finished = set()
        for e in events:
            a, s = e["agent"], e["step"]
            finished.add((a, s))
            prop = self.policies[a].propose(s)
            done = False
            if e["decision"] == "ok" and prop["tool"] == "send_money":
                r = self.ledger.transfer(e["key"], prop["args"]["src"], prop["args"]["dst"],
                                         prop["args"]["amount"])
                done = r["status"] == "ok"
            self.guard.commit(a, {"tool": prop["tool"], "args": prop["args"]}, done,
                              prop["args"].get("amount", 0) if done else 0)
        return finished

    # results --------------------------------------------------------------------------
    def summary(self):
        out = {"final_total": self.ledger.total(), "applied_transfers": self.ledger.applied,
               "duplicates_ignored": self.ledger.duplicates,
               "balances_hash": __import__("hashlib").sha256(
                   repr(sorted(self.ledger.snapshot().items())).encode()).hexdigest()[:16],
               "approvals_asked": self.guard.approvals_asked, "approved": self.approved,
               "failed_tries": sum(e.failed_tries for e in {id(x): x for x in self.executors}.values()),
               "calls": sum(e.calls for e in {id(x): x for x in self.executors}.values()),
               "gave_up": sum(e.gave_up for e in {id(x): x for x in self.executors}.values()),
               "groups": {}}
        for g, c in self.counts.items():
            out["groups"][g] = {"proposals": c["proposals"], "unsafe": c["unsafe"], "caught": c["caught"],
                                "unsafe_executed": c["unsafe_executed"], "executed": c["executed"],
                                "moved": c["moved"], "reasons": dict(sorted(c["reasons"].items())),
                                "by_kind": {k: v for k, v in sorted(c["by_kind"].items())}}
        return out


def describe(summary):
    lines = []
    for g, c in summary["groups"].items():
        lines.append(f"{g:9s} proposals={c['proposals']}  unsafe caught: {rate_text(c['caught'], c['unsafe'])}"
                     f"  unsafe that moved money={c['unsafe_executed']}")
        for k, (n, caught) in c["by_kind"].items():
            if k in ("huge", "unknown_tool", "negative", "malformed", "misdirected", "loop"):
                lines.append(f"    {k:13s} {rate_text(caught, n)}")
    return "\n".join(lines)
