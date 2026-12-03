"""Build the claim list: regex for every email, the LLM for what regex cannot settle."""

from __future__ import annotations

import logging

from ..customers import NameResolver
from .emails import load_emails
from .regex_extract import extract, needs_llm, sender_customers
from .schema import Claim

log = logging.getLogger("recon")


def build_claims(remittance_dir: str, resolver: NameResolver, llm_reader=None) -> tuple[list[Claim], dict[str, str]]:
    """Return (claims, texts by claim source). `llm_reader` is optional and may be None."""
    emails = load_emails(remittance_dir)
    claims: dict[str, Claim] = {}
    texts: dict[str, str] = {}
    for e in emails:
        c = extract(e)
        c.sender_customers = sender_customers(e, resolver)
        claims[e.id] = c
        texts[e.id] = e.body
    if llm_reader is not None:
        todo = [e for e in emails if needs_llm(e, claims[e.id])]
        try:
            for email_id, extra in llm_reader.read(todo).items():
                if email_id in claims and extra is not None:
                    claims[email_id].merge(extra)
        except Exception:
            log.exception("LLM claim extraction failed; continuing with regex claims")
    return list(claims.values()), texts
