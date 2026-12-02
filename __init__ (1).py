"""A made-up mobile-money ledger. Whole shillings only.

Rules that must always hold (the invariants):
  1. Total money never changes (money is moved, never made or lost).
  2. No balance goes below zero.
  3. One idempotency key changes the ledger at most once.
"""
import threading


class Ledger:
    def __init__(self, balances):
        self._balances = dict(balances)
        self._initial_total = sum(self._balances.values())
        self._done = {}          # key -> result of the first time this key was used
        self._lock = threading.Lock()
        self.applied = 0         # transfers that really moved money
        self.duplicates = 0      # repeats of a key that we ignored

    def accounts(self):
        return list(self._balances)

    def balance(self, name):
        with self._lock:
            return self._balances[name]

    def snapshot(self):
        with self._lock:
            return dict(self._balances)

    def total(self):
        with self._lock:
            return sum(self._balances.values())

    def lookup(self, key):
        """Did this key already happen? Returns the first result or None."""
        with self._lock:
            return self._done.get(key)

    def transfer(self, key, src, dst, amount):
        with self._lock:
            if key in self._done:
                self.duplicates += 1
                return dict(self._done[key], duplicate=True)
            if src not in self._balances or dst not in self._balances or src == dst:
                result = {"status": "unknown_account"}
            elif not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
                result = {"status": "bad_amount"}
            elif self._balances[src] < amount:
                result = {"status": "insufficient_funds"}
            else:
                self._balances[src] -= amount
                self._balances[dst] += amount
                self.applied += 1
                result = {"status": "ok", "amount": amount}
            self._done[key] = result
            return dict(result)

    def check_invariants(self):
        with self._lock:
            if sum(self._balances.values()) != self._initial_total:
                raise AssertionError("money was created or lost")
            if min(self._balances.values()) < 0:
                raise AssertionError("a balance is negative")
        return True
