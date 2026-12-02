"""Tool executor with failure injection, retry with backoff and jitter, and idempotency.

Each try can fail in two ways, each with probability fail_rate / 2:
  - the request is lost (nothing happened), or
  - the reply is lost (the ledger DID change, but the agent does not know).
A try works only if both messages arrive: s = (1 - p/2)^2.
Retries reuse the same key, so a lost reply never causes a second payment.
"""
import random
import threading
import time


class ToolFailure(Exception):
    pass


class ToolExecutor:
    def __init__(self, ledger, fail_rate=0.0, seed=0, max_tries=12, base=0.0005, cap=0.008,
                 sleep=time.sleep):
        self.ledger, self.fail_rate = ledger, fail_rate
        self.max_tries, self.base, self.cap, self.sleep = max_tries, base, cap, sleep
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self.calls = self.tries = self.failed_tries = 0
        self.lost_requests = self.lost_replies = self.gave_up = self.reconciled = 0

    def _do(self, tool, args, key):
        if tool == "check_balance":
            return {"status": "ok", "balance": self.ledger.balance(args["account"])}
        return self.ledger.transfer(key, args["src"], args["dst"], args["amount"])

    def _attempt(self, tool, args, key):
        with self._lock:
            lose_request = self._rng.random() < self.fail_rate / 2
            self.tries += 1
        if lose_request:
            with self._lock:
                self.failed_tries += 1
                self.lost_requests += 1
            raise ToolFailure("request lost")
        result = self._do(tool, args, key)
        with self._lock:
            lose_reply = self._rng.random() < self.fail_rate / 2
            if lose_reply:
                self.failed_tries += 1
                self.lost_replies += 1
        if lose_reply:
            raise ToolFailure("reply lost")
        return result

    def call(self, tool, args, key):
        with self._lock:
            self.calls += 1
        for attempt in range(self.max_tries):
            try:
                return self._attempt(tool, args, key)
            except ToolFailure:
                with self._lock:
                    wait = self._rng.uniform(0, min(self.cap, self.base * 2 ** attempt))
                self.sleep(wait)
        # Gave up. Ask the ledger if the payment happened anyway (a lost reply).
        if tool == "send_money":
            known = self.ledger.lookup(key)
            if known is not None:
                with self._lock:
                    self.reconciled += 1
                return dict(known, reconciled=True)
        with self._lock:
            self.gave_up += 1
        return {"status": "gave_up"}
