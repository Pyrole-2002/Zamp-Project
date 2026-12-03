"""Customer profiles and the name resolver.

Bank descriptions carry names in many shapes: full legal name, a truncated prefix
("BRIGHTPATHENGI"), a space-squashed form ("KAVERIPHAR"), or a trading name behind a
gateway ("PAYU*GADGETGURU"). The resolver finds, for a piece of text, which customers it
could refer to and how strongly. Similar names (two "Kaveri" companies) yield several
customers with split strength, never a confident guess.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from . import config
from .models import Customer
from .text import common_prefix_len, core_name, squash, words

# Phrases in contract notes that name a trading name. New phrasings are added here.
_TRADING_PATTERNS = (
    re.compile(r"trades?\s+as\s+['\"‘’“”]?([^'\"‘’“”,;.]+)", re.I),
    re.compile(r"(?:d/b/a|doing business as|brand(?:ed)? as|known as)\s+['\"‘’“”]?([^'\"‘’“”,;.]+)", re.I),
)
_GATEWAY_NOTE = re.compile(r"payment gateway|gateway", re.I)


@dataclass
class Profile:
    customer: Customer
    keys: set[str] = field(default_factory=set)          # squashed name variants
    trading_names: set[str] = field(default_factory=set)
    uses_gateway: bool = False


def build_profiles(customers: dict[str, Customer]) -> dict[str, Profile]:
    profiles = {}
    for c in customers.values():
        p = Profile(c)
        for name in (c.legal_name, *c.aliases):
            for key in (squash(name), core_name(name)):
                if len(key) >= 3:
                    p.keys.add(key)
        for pat in _TRADING_PATTERNS:
            for m in pat.finditer(c.notes or ""):
                t = squash(m.group(1))
                if len(t) >= 3:
                    p.trading_names.add(t)
                    p.keys.add(t)
        p.uses_gateway = bool(_GATEWAY_NOTE.search(c.notes or ""))
        profiles[c.id] = p
    return profiles


class NameResolver:
    """Find customers named (possibly truncated) inside free text."""

    def __init__(self, profiles: dict[str, Profile]):
        self.profiles = profiles
        self._index: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for cid, p in profiles.items():
            for key in p.keys:
                self._index[key[:4]].append((cid, key))

    def add_alias(self, customer_id: str, name: str) -> None:
        key = squash(name)
        if len(key) >= 4 and customer_id in self.profiles:
            self.profiles[customer_id].keys.add(key)
            self._index[key[:4]].append((customer_id, key))

    def resolve(self, text: str) -> dict[str, float]:
        """customer_id -> strength (1.0 = unique and confident)."""
        ws = words(text)
        squashed = "".join(ws)
        starts, pos = [], 0
        for w in ws:
            starts.append(pos)
            pos += len(w)
        best: dict[str, int] = {}
        consistent: set[str] = set()
        for i in starts:
            for cid, key in self._index.get(squashed[i:i + 4], ()):
                n = common_prefix_len(squashed[i:], key)
                full = n == len(key)
                if n >= config.NAME_MIN_PREFIX or full:
                    # A full key match is worth a little more than the same prefix of a longer key.
                    score = n + (1 if full else 0)
                    if score > best.get(cid, 0):
                        best[cid] = score
                    # Consistent: the key explains all remaining name text, or the whole key is present.
                    # "CRESTLINE PA" is consistent with Crestline Packaging, contradicted for Crestline Software.
                    if full or i + n == len(squashed):
                        consistent.add(cid)
        if not best:
            return {}
        if consistent:
            if len(consistent) == 1:
                return {next(iter(consistent)): 1.0}
            best = {cid: s for cid, s in best.items() if cid in consistent}
        ranked = sorted(best.items(), key=lambda kv: -kv[1])
        top = ranked[0][1]
        close = [cid for cid, s in ranked if top - s < config.NAME_UNIQUE_MARGIN]
        if len(close) == 1:
            return {close[0]: 1.0}
        return {cid: 1.0 / len(close) for cid in close}
