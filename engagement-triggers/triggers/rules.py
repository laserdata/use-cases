"""The trigger rules, shared by the live trigger service and the offline ground truth.

Each rule is a pure function of the user's events in the last WINDOW of event time (the event's
own created_ns), so the same events in the same per-user order always fire the same actions,
whether read live, re-read after a restart, or replayed offline from the producers' logs:

  offer    a product view that is the user's 3rd view of that product in the last 5 minutes
  push     an add-to-cart that is the user's 3rd in the last 5 minutes, with no purchase in them
  segment  a purchase that takes the user's spend in the last 5 minutes from under $200 to $200+

These rules are illustrative; a real service plugs in its own. What matters for the test is that
an action depends on every earlier event from the same user, so a lost, repeated or reordered event,
or state lost in a restart, changes the actions that fire.
"""
from __future__ import annotations

import os
from collections import deque

import schema as s

WINDOW_NS = int(float(os.environ.get("TRIG_WINDOW_S", "300")) * 1e9)
VIEWS_FOR_OFFER = 3
CARTS_FOR_PUSH = 3
SEGMENT_CENTS = 20_000


class Users:
    """Per-user state: the user's events in the last WINDOW, oldest first."""

    def __init__(self):
        self.recent: dict[int, deque] = {}

    def apply(self, user: int, t: int, kind: int, product: int, cents: int) -> tuple[int, int]:
        """Adds one event and returns (rule, product) for the action it fires, or (0, 0)."""
        h = self.recent.get(user)
        if h is None:
            h = self.recent[user] = deque()
        while h and t - h[0][0] >= WINDOW_NS:
            h.popleft()
        fired = 0
        if kind == s.VIEW:
            n = 1 + sum(1 for e in h if e[1] == s.VIEW and e[2] == product)
            fired = s.OFFER if n == VIEWS_FOR_OFFER else 0
        elif kind == s.CART:
            carts = 1 + sum(1 for e in h if e[1] == s.CART)
            bought = any(e[1] == s.PURCHASE for e in h)
            fired = s.PUSH if carts == CARTS_FOR_PUSH and not bought else 0
        elif kind == s.PURCHASE:
            before = sum(e[3] for e in h if e[1] == s.PURCHASE)
            fired = s.SEGMENT if before < SEGMENT_CENTS <= before + cents else 0
        h.append((t, kind, product, cents))
        return fired, product if fired else 0

    def sweep(self, now_t: int) -> int:
        """Drops users with no event in the last WINDOW, so state stays bounded."""
        old = [u for u, h in self.recent.items() if not h or now_t - h[-1][0] >= WINDOW_NS]
        for u in old:
            del self.recent[u]
        return len(old)
