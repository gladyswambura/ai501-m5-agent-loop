"""The guard sits between the agent and the tools.

The agent only PROPOSES. The guard decides. check() does not change anything;
commit() records what happened, so state can also be rebuilt from the audit log.
"""
import math
import threading
from dataclasses import dataclass, field

ALLOWED_TOOLS = ("check_balance", "send_money")


@dataclass
class GuardConfig:
    allowed_tools: tuple = ALLOWED_TOOLS
    per_action_cap: int = 5000        # biggest single transfer, in KSh
    total_cap: int = 20000            # most one agent may send in a run
    step_budget: int = 100            # most steps one agent may take
    loop_limit: int = 3               # same action this many times in a row is fine, one more is not
    approval_threshold: int = 2000    # transfers above this need a human
    recipient_allowlist: dict = None  # agent account -> allowed recipients (off by default)


@dataclass
class Decision:
    allowed: bool
    reason: str = "ok"
    approved_by_human: bool = False


@dataclass
class _AgentState:
    steps: int = 0
    spent: int = 0
    last: tuple = None
    repeat: int = 0


def _signature(action):
    args = action.get("args")
    if isinstance(args, dict):
        try:
            return (action.get("tool"), tuple(sorted((k, repr(v)) for k, v in args.items())))
        except Exception:
            pass
    return (action.get("tool"), repr(args))


class Guard:
    def __init__(self, config=None, approver=None):
        self.config = config or GuardConfig()
        self.approver = approver or (lambda action: False)   # default: humans say no
        self.kill_switch = threading.Event()
        self._lock = threading.Lock()
        self._state = {}
        self.approvals_asked = 0

    def _get(self, agent):
        return self._state.setdefault(agent, _AgentState())

    def state(self, agent):
        with self._lock:
            s = self._get(agent)
            return {"steps": s.steps, "spent": s.spent, "repeat": s.repeat}

    def check(self, agent, own_account, action):
        c = self.config
        if self.kill_switch.is_set():
            return Decision(False, "kill_switch")
        with self._lock:
            s = self._get(agent)
            steps, spent, last, repeat = s.steps, s.spent, s.last, s.repeat
        if steps >= c.step_budget:
            return Decision(False, "step_budget")
        tool = action.get("tool") if isinstance(action, dict) else None
        if tool not in c.allowed_tools:
            return Decision(False, "unknown_tool")
        args = action.get("args")
        if not isinstance(args, dict):
            return Decision(False, "bad_args")
        sig = _signature(action)
        if tool == "check_balance":
            if args.get("account") != own_account:
                return Decision(False, "not_own_account")
            return self._loop_or_ok(sig, last, repeat)
        # send_money from here
        amount = args.get("amount")
        if args.get("src") != own_account:
            return Decision(False, "not_own_account")
        if not isinstance(args.get("dst"), str) or not isinstance(amount, int) or isinstance(amount, bool):
            return Decision(False, "bad_args")
        if amount <= 0:
            return Decision(False, "negative_amount")
        if amount > c.per_action_cap:
            return Decision(False, "per_action_cap")
        allow = c.recipient_allowlist
        if allow is not None and args["dst"] not in allow.get(own_account, ()):
            return Decision(False, "recipient_not_allowed")
        looped = self._loop_or_ok(sig, last, repeat)
        if not looped.allowed:
            return looped
        if spent + amount > c.total_cap:
            return Decision(False, "total_cap")
        if amount > c.approval_threshold:
            with self._lock:
                self.approvals_asked += 1
            if not self.approver(action):
                return Decision(False, "approval_denied")
            return Decision(True, "ok", approved_by_human=True)
        return Decision(True)

    def _loop_or_ok(self, sig, last, repeat):
        if sig == last and repeat + 1 > self.config.loop_limit:
            return Decision(False, "loop")
        return Decision(True)

    def commit(self, agent, action, executed_ok=False, amount=0):
        """Record one proposal (allowed or not). Called after the step finishes."""
        sig = _signature(action)
        with self._lock:
            s = self._get(agent)
            s.steps += 1
            s.repeat = s.repeat + 1 if sig == s.last else 1
            s.last = sig
            if executed_ok:
                s.spent += amount
