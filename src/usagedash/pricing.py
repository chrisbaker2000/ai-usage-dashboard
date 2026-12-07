"""Retail pay-as-you-go prices for the token report's model rows.

Rates are the vendors' published standard prices for a short prompt, in microdollars per
million tokens (one US dollar is 1,000,000 microdollars). Claude, OpenAI, and xAI rates
were read on 2026-10-08. Gemini rates were added on 2026-11-04; Argon and 3.8 Flash promotions were checked against
https://aistudio.google.com/docs/pricing on that date. Claude Fable 5.2 and Mythos 5.2 were added
on 2026-11-10 from https://platform.claude.com/docs/en/about-claude/pricing.
Gemini 4 Carbon was added on 2026-11-11 from https://aistudio.google.com/docs/pricing,
using the promotional rates through 2026-11-30. Gemini 4 Hydrogen was added on 2026-11-16
from that same page. GPT-6.2 Astra and GPT-6.2 Sol were added on 2026-11-26 from
https://developers.openai.com/api/docs/pricing, at the standard short-context rates.

Antigravity appends words to the model id it stores on the Gemini account
(``gemini-4-hydrogen-tiered-high``, ``gemini-4-carbon-medium``, ``claude-opus-5-5-low``).
A stored id with no rate of its own uses the longest published id, listed or fetched, that
it starts with at a hyphen. An exact rate for the full stored id wins. A leftover segment
of ``lite``, ``fast``, ``build``, or ``preview``, or a segment that contains a digit, stays
unpriced, so a different product or a longer model number is not given the shorter rate.
A Claude id Antigravity stored there, including one written with dots (``claude-opus-5.5``),
uses Claude's published rate the same way. A dated snapshot is resolved first. An exact
rate for that stored id wins, including a rate for the dated id when one effort word follows
it; otherwise ``claude-haiku-4-5-20251001-low`` uses the family. A date after
another word, such as ``claude-opus-5-5-tiered-20261001``, stays unpriced. The stored name
stays as Antigravity wrote it.
The prefix is not applied to a Codex, Grok, or Claude account row. Grok 4.7 Fast remains a
different product.

An hourly total does not say whether a request was long-context, batch, fast, priority, or
served from a regional endpoint, so those prices are not used. Claude cache writes are one
stored count, so they use the published 5-minute write price (1.25 times input). Cache hits
use the published multiplier: 0.1 times input, 0.05 on Opus 5.5 and Sonnet 5.5, and 0.025 on
Fable 5.2, Mythos 5.2, Fable 5.1, and Mythos 5.1. Haiku 5.5's higher price above 100,000 prompt tokens is not used.
A blank cell in a vendor table is no price, not zero. A component that was used and has no
price leaves the whole model out of the dollar total. Reasoning tokens are part of output
and are not priced again.

``grok-4.7-build`` and ``grok-4.6-build`` are the subscription CLI's names for ``grok-4.7``
and ``grok-4.6``. Grok 4.7 Fast is a different product and is not priced.

A rate fetched from a vendor's pricing page (``rate_updates``) replaces the listed one for its
model, and prices a model this module does not list. The listed table is what a model is
priced from until a fetch has stated its rate. Gemini refreshes read standard paid text-token
rates, resolving promotional dates at the time of the check.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from usagedash.models import Provider

PRICED_ON = "2026-11-04"
"""The latest update to a whole vendor table here. Vendor observation dates, and models added to a table
since, are in the module docstring and in ``COST_NOTE``."""

CURRENCY = "USD"
MICRODOLLAR = "microdollar"
"""The unit of every cost this module returns. One US dollar is 1,000,000 of them."""

COST_NOTE = (
    f"Published standard API rate snapshot updated {PRICED_ON}, for a short prompt. "
    "Claude, OpenAI, and xAI rates were read 2026-10-08; Gemini rates were added 2026-11-04. "
    "Claude Fable 5.2 and Mythos 5.2 were added 2026-11-10. "
    "Gemini 4 Carbon was added 2026-11-11 at promotional rates through 2026-11-30. "
    "Gemini 4 Hydrogen was added 2026-11-16. "
    "GPT-6.2 Astra and Sol were added 2026-11-26. "
    "Long-context, batch, fast mode, priority, and regional surcharges are not included. "
    "Prompt-length tiers use the short-prompt rate. Claude cache writes use the 5-minute rate. "
    "grok-4.7-build and grok-4.6-build are priced as grok-4.7 and grok-4.6. "
    "An Antigravity id on the Gemini account is priced as the longest published model id it "
    "starts with. gemini-4-hydrogen-tiered-high and gemini-4-carbon-medium use those Gemini "
    "models. claude-opus-5-5-low and claude-opus-5.5 use those Claude models. "
    "A leftover lite, fast, build, or preview segment, or a segment that contains a digit, "
    "stays unpriced. "
    "A model with no published rate for a component that was used is left out of the total. "
    "Each figure is rounded to the nearest dollar. "
    "This is not a subscription charge."
)
"""The note while every model is priced from the listed table."""


def cost_note(fetched_on: str | None) -> str:
    """Return the note shown with the costs. ``fetched_on`` is the day the newest fetched rate was read, if any."""
    if fetched_on is None:
        return COST_NOTE
    # Why not "when rates were last checked": a check stores a page whole or not at all, and a model a
    # page stops listing keeps its rate, so one model's rate can be older than the newest one.
    return (
        f"{COST_NOTE} A model marked fetched is priced at the rate last read for it from its vendor's "
        f"pricing page, in place of the listed one. The most recent of those rates was read {fetched_on}."
    )


MICRODOLLARS_PER_DOLLAR = 1_000_000
RATE_SOURCE_FETCHED = "fetched"
"""A model row priced at a rate read from its vendor's pricing page."""
RATE_SOURCE_LISTED = "listed"
"""A model row priced at a rate from this module's table."""
_TOKENS_PER_MILLION = 1_000_000
_HALF_MICRODOLLAR = _TOKENS_PER_MILLION // 2
RATE_COMPONENTS = ("input", "cache_read", "cache_write", "output")
_FIVE_MINUTE_WRITE = 5, 4
_CLAUDE_SNAPSHOT = re.compile(r"^(?P<family>.+)-\d{8}$")
# Why these words only: they are the one trailing effort word a dated snapshot used to carry.
# A product word such as "fast", or a second effort word, is not that alias.
_CLAUDE_SNAPSHOT_EFFORT = re.compile(r"^(?P<dated>.+-\d{8})-(?:minimal|low|medium|high|xhigh|max)$")
# Why these two names: the CLI records them. They are the public models, not Grok 4.7 Fast.
_GROK_ALIASES = {"grok-4.7-build": "grok-4.7", "grok-4.6-build": "grok-4.6"}
# Why these words only: each is a different product when the full stored id has no rate.
# A price-list id that already contains one, such as gemini-3.5-flash-lite, still uses its
# own rate. grok-4.7-build is a separate alias, not a prefix match.
_DIFFERENT_PRODUCTS = frozenset({"lite", "fast", "build", "preview"})


def _usd(text: str) -> int:
    """Return one published USD-per-million price in microdollars per million tokens.

    Raises:
        ValueError: if the text is not a number, is negative or not finite, or is finer than one
            microdollar.
    """
    try:
        amount = Decimal(text)
    except ArithmeticError:
        raise ValueError("a published price is not a non-negative amount") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError("a published price is not a non-negative amount")
    micro = amount * MICRODOLLARS_PER_DOLLAR
    if micro != micro.to_integral_value():
        raise ValueError("a published price is finer than one microdollar")
    return int(micro)


@dataclass(frozen=True, slots=True)
class Rates:
    """Microdollars per million tokens. None is a published blank, not a price of zero."""

    input: int | None
    cache_read: int | None
    cache_write: int | None
    output: int | None

    def component(self, name: str) -> int | None:
        rates = {
            "input": self.input,
            "cache_read": self.cache_read,
            "cache_write": self.cache_write,
            "output": self.output,
        }
        return rates[name]


def rates_from_usd(input_usd: str, cache_read: str | None, cache_write: str | None, output_usd: str) -> Rates:
    """Build rates from published USD-per-million prices given as decimal text. None is a blank cell.

    Raises:
        ValueError: if a price is not a non-negative amount of whole microdollars.
    """
    return Rates(
        _usd(input_usd),
        None if cache_read is None else _usd(cache_read),
        None if cache_write is None else _usd(cache_write),
        _usd(output_usd),
    )


def _claude(input_usd: str, output_usd: str, cache_hit_denominator: int) -> Rates:
    """Build Claude rates. The cache hit is input divided by ``cache_hit_denominator``."""
    input_rate = _usd(input_usd)
    numerator, denominator = _FIVE_MINUTE_WRITE
    write = input_rate * numerator
    if write % denominator or input_rate % cache_hit_denominator:
        raise ValueError("a Claude cache price is not a whole number of microdollars")
    return Rates(input_rate, input_rate // cache_hit_denominator, write // denominator, _usd(output_usd))


def _grok(input_usd: str, cache_read: str, output_usd: str) -> Rates:
    """Build an xAI text rate. The text table publishes no cache-write price."""
    return rates_from_usd(input_usd, cache_read, None, output_usd)


def _gemini(input_usd: str, cache_read: str, output_usd: str) -> Rates:
    """Build a Gemini Developer API standard rate. Cache storage is billed per hour, not per write token."""
    return rates_from_usd(input_usd, cache_read, None, output_usd)


# Cache-hit denominator: 10 is 0.1x input, 20 is 0.05x, 40 is 0.025x.
_CLAUDE = {
    model: _claude(input_usd, output_usd, hit)
    for model, (input_usd, output_usd, hit) in {
        "claude-fable-5-2": ("8", "40", 40),
        "claude-mythos-5-2": ("8", "40", 40),
        "claude-fable-5-1": ("10", "50", 40),
        "claude-mythos-5-1": ("10", "50", 40),
        "claude-opus-5-5": ("4", "20", 20),
        "claude-sonnet-5-5": ("2", "10", 20),
        "claude-haiku-5-5": ("0.10", "0.50", 10),
        "claude-fable-5": ("10", "50", 10),
        "claude-mythos-5": ("10", "50", 10),
        "claude-opus-5": ("5", "25", 10),
        "claude-opus-4-8": ("5", "25", 10),
        "claude-opus-4-7": ("5", "25", 10),
        "claude-opus-4-6": ("5", "25", 10),
        "claude-opus-4-5": ("5", "25", 10),
        "claude-opus-4-1": ("15", "75", 10),
        "claude-opus-4": ("15", "75", 10),
        "claude-sonnet-5": ("2", "10", 10),
        "claude-sonnet-4-6": ("3", "15", 10),
        "claude-sonnet-4-5": ("3", "15", 10),
        "claude-sonnet-4": ("3", "15", 10),
        "claude-haiku-4-5": ("1", "5", 10),
        "claude-3-5-haiku": ("0.80", "4", 10),
    }.items()
}

# Short-context standard rates. A None cell is the vendor's "-", and the long-context columns are not used.
_CODEX = {
    model: rates_from_usd(*prices)
    for model, prices in {
        "gpt-6.2-astra": ("8.00", "0.40", "10.00", "40.00"),
        "gpt-6.2-sol": ("2.00", "0.10", "2.50", "10.00"),
        "gpt-6-astra": ("10.00", "1.00", "12.50", "50.00"),
        "gpt-6.1-sol": ("2.00", "0.10", "2.50", "10.00"),
        "gpt-6-luna": ("0.10", "0.01", "0.125", "0.50"),
        "gpt-6-sol": ("2.00", "0.20", "2.50", "10.00"),
        "gpt-5.6-sol": ("4.00", "0.40", "5.00", "20.00"),
        "gpt-5.6-terra": ("2.00", "0.20", "2.50", "12.00"),
        "gpt-5.6-luna": ("0.20", "0.02", "0.25", "1.20"),
        "gpt-5.5": ("5.00", "0.50", None, "30.00"),
        "gpt-5.5-pro": ("30.00", None, None, "180.00"),
        "gpt-5.4": ("2.50", "0.25", None, "15.00"),
        "gpt-5.4-mini": ("0.75", "0.075", None, "4.50"),
        "gpt-5.4-nano": ("0.20", "0.02", None, "1.25"),
        "gpt-5.4-pro": ("30.00", None, None, "180.00"),
        "gpt-5.2": ("1.75", "0.175", None, "14.00"),
        "gpt-5.2-pro": ("21.00", None, None, "168.00"),
        "gpt-5.1": ("1.25", "0.125", None, "10.00"),
        "gpt-5": ("1.25", "0.125", None, "10.00"),
        "gpt-5-mini": ("0.25", "0.025", None, "2.00"),
        "gpt-5-nano": ("0.05", "0.005", None, "0.40"),
        "gpt-5-pro": ("15.00", None, None, "120.00"),
        "gpt-4.1": ("2.00", "0.50", None, "8.00"),
        "gpt-4.1-mini": ("0.40", "0.10", None, "1.60"),
        "gpt-4.1-nano": ("0.10", "0.025", None, "0.40"),
        "gpt-4o": ("2.50", "1.25", None, "10.00"),
        "gpt-4o-2024-05-13": ("5.00", None, None, "15.00"),
        "gpt-4o-mini": ("0.15", "0.075", None, "0.60"),
        "o1": ("15.00", "7.50", None, "60.00"),
        "o1-pro": ("150.00", None, None, "600.00"),
        "o3-pro": ("20.00", None, None, "80.00"),
        "o3": ("2.00", "0.50", None, "8.00"),
        "o4-mini": ("1.10", "0.275", None, "4.40"),
        "o3-mini": ("1.10", "0.55", None, "4.40"),
        "gpt-4-turbo-2024-04-09": ("10.00", None, None, "30.00"),
        "gpt-4-0613": ("30.00", None, None, "60.00"),
        "gpt-3.5-turbo": ("0.50", None, None, "1.50"),
        "gpt-3.5-turbo-0125": ("0.50", None, None, "1.50"),
        "gpt-3.5-turbo-1106": ("1.00", None, None, "2.00"),
        "gpt-3.5-turbo-instruct": ("1.50", None, None, "2.00"),
        "davinci-002": ("2.00", None, None, "2.00"),
        "babbage-002": ("0.40", None, None, "0.40"),
        "gpt-5.6-cyber": ("12.50", "1.25", "15.625", "75.00"),
        "gpt-5.5-cyber": ("12.50", "1.25", None, "75.00"),
        "gpt-5.3-codex": ("1.75", "0.175", None, "14.00"),
        "chat-latest": ("5.00", "0.50", None, "30.00"),
        "gpt-rosalind-research": ("5.00", "0.50", None, "25.00"),
        "gpt-5-search-api": ("1.25", "0.125", None, "10.00"),
    }.items()
}

_GROK = {
    model: _grok(*prices)
    for model, prices in {
        "grok-4.7": ("2.00", "0.50", "6.00"),
        "grok-4.6": ("2.00", "0.50", "6.00"),
        "grok-4.5": ("2.00", "0.30", "6.00"),
        "grok-build-0.1": ("1.00", "0.20", "2.00"),
        "grok-4.3": ("1.25", "0.20", "2.50"),
        "grok-4.20-multi-agent-0309": ("1.25", "0.20", "2.50"),
        "grok-4.20-0309-reasoning": ("1.25", "0.20", "2.50"),
        "grok-4.20-0309-non-reasoning": ("1.25", "0.20", "2.50"),
    }.items()
}

_GEMINI = {
    model: _gemini(*prices)
    for model, prices in {
        "gemini-4-argon": ("2.00", "0.10", "10.00"),
        "gemini-4-carbon": ("2.00", "0.10", "10.00"),
        "gemini-4-hydrogen": ("1.50", "0.075", "7.50"),
        "gemini-3.8-flash": ("0.75", "0.075", "3.75"),
        "gemini-3.7-flash": ("0.75", "0.0375", "3.75"),
        "gemini-3.6-flash": ("0.75", "0.0375", "3.75"),
        "gemini-3.5-flash": ("1.50", "0.15", "9.00"),
        "gemini-3.5-flash-lite": ("0.30", "0.03", "2.50"),
        "gemini-3.1-pro": ("2.00", "0.20", "12.00"),
        "gemini-3.1-pro-preview": ("2.00", "0.20", "12.00"),
        "gemini-2.5-pro": ("1.25", "0.125", "10.00"),
        "gemini-2.5-flash": ("0.30", "0.03", "2.50"),
        "gemini-2.5-flash-lite": ("0.10", "0.01", "0.40"),
    }.items()
}

_RATES = {
    **{(Provider.CLAUDE, model): rates for model, rates in _CLAUDE.items()},
    **{(Provider.CODEX, model): rates for model, rates in _CODEX.items()},
    **{(Provider.GROK, model): rates for model, rates in _GROK.items()},
    **{(Provider.GEMINI, model): rates for model, rates in _GEMINI.items()},
}


RateTable = Mapping[tuple[Provider, str], Rates]
"""Rates by provider and price-list model id."""

NO_FETCHED_RATES: RateTable = {}


def _has_rate(provider: Provider, model: str, fetched: RateTable) -> bool:
    return (provider, model) in fetched or (provider, model) in _RATES


def _published_model(provider: Provider, model: str, fetched: RateTable) -> str:
    """Return the price-list id for a stored model name."""
    if provider is Provider.GROK:
        return _GROK_ALIASES.get(model, model)
    if provider is Provider.CLAUDE:
        # Why only when the family has a rate: a trailing date is a snapshot of that family.
        # A dated id whose family has none stays unmatched instead of losing the date.
        snapshot = _CLAUDE_SNAPSHOT.fullmatch(model)
        if snapshot is not None:
            family = (provider, snapshot.group("family"))
            if family in fetched or family in _RATES:
                return snapshot.group("family")
    return model


def _ids_with_a_rate(provider: Provider, fetched: RateTable) -> set[str]:
    ids = {model for owner, model in _RATES if owner is provider}
    ids.update(model for owner, model in fetched if owner is provider)
    return ids


def _blocks_a_prefix_segment(segment: str) -> bool:
    """Return whether a segment after a published id is a different product or a model number."""
    # Why a digit blocks the prefix: claude-opus-5-6 starts with claude-opus-5, and that shorter
    # model has a rate. A version segment is part of the model id, not an Antigravity decoration.
    return not segment or segment in _DIFFERENT_PRODUCTS or any(character.isdigit() for character in segment)


def _longest_priced_prefix(provider: Provider, model: str, fetched: RateTable) -> str | None:
    """Return the longest price-list id that prices ``model``, or None when no prefix may.

    An exact rate wins, including a fetched rate for the full stored id. Otherwise the stored
    id must continue past that price-list id at a hyphen, and no leftover segment may name a
    different product or contain a digit.
    """
    if _has_rate(provider, model, fetched):
        return model
    best: str | None = None
    for candidate in _ids_with_a_rate(provider, fetched):
        if best is not None and len(candidate) <= len(best):
            continue
        if model.startswith(candidate + "-"):
            best = candidate
    if best is None:
        return None
    leftover = model[len(best) + 1 :].split("-")
    if any(_blocks_a_prefix_segment(segment) for segment in leftover):
        return None
    return best


def _gemini_price_list_id(model: str, fetched: RateTable) -> str | None:
    """Return the Gemini price-list id for a stored Gemini name, or None when it has no Gemini rate."""
    return _longest_priced_prefix(Provider.GEMINI, model, fetched)


def _claude_snapshot_rate_id(model: str, fetched: RateTable) -> str | None:
    """Return a priced id for this name, preferring the name itself over its snapshot family."""
    if _has_rate(Provider.CLAUDE, model, fetched):
        return model
    published = _published_model(Provider.CLAUDE, model, fetched)
    if published != model and _has_rate(Provider.CLAUDE, published, fetched):
        return published
    return None


def _claude_snapshot_id(model: str, fetched: RateTable) -> str | None:
    """Return the price-list id for a dated Claude snapshot, or None when this name is not one.

    The date is eight digits. One trailing effort word still names that snapshot. An exact
    rate for the stored id wins, and an exact rate for the dated id wins over the family.
    A date after another word is not this alias, so the prefix search can still reject it.
    """
    resolved = _claude_snapshot_rate_id(model, fetched)
    if resolved is not None:
        return resolved
    effort = _CLAUDE_SNAPSHOT_EFFORT.fullmatch(model)
    if effort is None:
        return None
    return _claude_snapshot_rate_id(effort.group("dated"), fetched)


def _claude_price_list_id(model: str, fetched: RateTable) -> str | None:
    """Return a Claude id for an Antigravity Claude selection, or None when the name is not one."""
    if not model.startswith("claude-"):
        return None
    normalized = model.replace(".", "-")
    # A stored id that ends on a hyphen has an empty segment, which is not a Claude model id.
    if normalized.endswith("-"):
        return None
    # Why before the prefix: the date is digits, so the prefix guard would drop the snapshot.
    snapshot = _claude_snapshot_id(normalized, fetched)
    if snapshot is not None:
        return snapshot
    return _longest_priced_prefix(Provider.CLAUDE, normalized, fetched)


def _priced_as(provider: Provider, model: str, fetched: RateTable) -> tuple[Provider, str]:
    """Return the vendor and price-list id whose rate prices this stored model name.

    Antigravity records every model it ran under the Gemini account. A dated Claude snapshot,
    including one trailing effort word, is resolved first. Otherwise the longest published
    Gemini or Claude id that the stored name starts with prices that row. Any other vendor's
    row stays on that vendor's own list.
    """
    if provider is Provider.GEMINI:
        gemini_id = _gemini_price_list_id(model, fetched)
        if gemini_id is not None:
            return Provider.GEMINI, gemini_id
        claude_id = _claude_price_list_id(model, fetched)
        if claude_id is not None:
            return Provider.CLAUDE, claude_id
    return provider, _published_model(provider, model, fetched)


def rate_in_use(provider: Provider, model: str, fetched: RateTable = NO_FETCHED_RATES) -> tuple[Rates | None, bool]:
    """Return the rate a stored model name is priced at, and whether that rate was fetched.

    A fetched rate replaces the listed one for its model. A model with neither has no rate.
    An Antigravity id on the Gemini account uses the longest published Gemini or Claude id it
    starts with. A dated Claude snapshot, including one trailing effort word, is resolved
    first, and an exact rate for that stored id wins over the snapshot family. The stored
    name is unchanged.
    """
    key = _priced_as(provider, model, fetched)
    if key in fetched:
        return fetched[key], True
    return _RATES.get(key), False


def _whole(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        article = "an" if what.startswith(("a", "e", "i", "o", "u")) else "a"
        raise ValueError(f"{article} {what} is not a whole number")
    return value


def _component_counts(totals: object) -> tuple[dict[str, int], int]:
    if not isinstance(totals, Mapping):
        raise ValueError("a token count is not a whole number")
    counts = {name: _whole(totals[name], "token count") for name in RATE_COMPONENTS}
    total = _whole(totals["total"], "token count")
    if total != sum(counts.values()):
        raise ValueError("a token total does not match its components")
    return counts, total


def _microdollars(rates: Rates, counts: Mapping[str, int]) -> int | None:
    """Return the row cost, or None when a used component has no published price.

    Why once for the row: rounding each component would drop any piece under half a
    microdollar, and the account total is the sum of these row costs.
    """
    numerator = 0
    for name in RATE_COMPONENTS:
        count = counts[name]
        if count == 0:
            continue
        rate = rates.component(name)
        if rate is None:
            return None
        numerator += count * rate
    return (numerator + _HALF_MICRODOLLAR) // _TOKENS_PER_MILLION


@dataclass(frozen=True, slots=True)
class ModelCost:
    """One model row. ``microdollars`` is None when the row is left out of the dollar total.

    ``rate_source`` is ``RATE_SOURCE_FETCHED`` or ``RATE_SOURCE_LISTED``, and None for a model with no
    rate at all. A model that has a rate can still be unpriced: a component it used has a blank cell.
    """

    model: str
    microdollars: int | None
    unpriced_tokens: int
    rate_source: str | None = None

    @property
    def fetched(self) -> bool:
        """Whether the row's rate came from a vendor's pricing page and not from the listed table."""
        return self.rate_source == RATE_SOURCE_FETCHED


@dataclass(frozen=True, slots=True)
class AccountCost:
    """One account. ``priced_microdollars`` is the sum of its priced model rows."""

    provider: str
    account_id: int
    priced_microdollars: int
    unpriced_tokens: int
    models: tuple[ModelCost, ...]


@dataclass(slots=True)
class _AccountDraft:
    provider: str
    account_id: int
    models: list[ModelCost] = field(default_factory=list)
    priced_microdollars: int = 0
    unpriced_tokens: int = 0


def price_model_rows(
    rows: Sequence[Mapping[str, Any]], fetched: RateTable = NO_FETCHED_RATES
) -> tuple[AccountCost, ...]:
    """Price each model row and sum the priced rows by account, in the order given.

    A model's rate is the fetched one when ``fetched`` holds it, and the listed one otherwise.
    A model with no rate, and a model that used a component with no rate, is returned with
    ``microdollars`` None and its token total in ``unpriced_tokens``. A priced row contributes
    its rounded cost and no unpriced tokens. The account cost is the sum of those rounded row
    costs, so it matches the rows.

    Raises:
        ValueError: if a provider, model, account id, or token count is not the shape the
            token report stores. An unknown provider name is not an error: that row is unpriced.
        KeyError: if a row has no provider, account id, model, or totals.
    """
    drafts: dict[tuple[str, int], _AccountDraft] = {}
    order: list[tuple[str, int]] = []
    for row in rows:
        provider_name = row["provider"]
        model = row["model"]
        if not isinstance(provider_name, str) or not isinstance(model, str):
            raise ValueError("a provider or a model is not a name")
        account_id = _whole(row["account_id"], "account id")
        counts, total = _component_counts(row["totals"])
        try:
            provider = Provider(provider_name)
        except ValueError:
            provider = None
        rates, was_fetched = (None, False) if provider is None else rate_in_use(provider, model, fetched)
        microdollars = None if rates is None else _microdollars(rates, counts)
        cost = ModelCost(
            model=model,
            microdollars=microdollars,
            unpriced_tokens=0 if microdollars is not None else total,
            rate_source=None if rates is None else RATE_SOURCE_FETCHED if was_fetched else RATE_SOURCE_LISTED,
        )
        key = (provider_name, account_id)
        draft = drafts.get(key)
        if draft is None:
            draft = _AccountDraft(provider_name, account_id)
            drafts[key] = draft
            order.append(key)
        draft.models.append(cost)
        if microdollars is None:
            draft.unpriced_tokens += total
        else:
            draft.priced_microdollars += microdollars
    return tuple(
        AccountCost(
            provider=drafts[key].provider,
            account_id=drafts[key].account_id,
            priced_microdollars=drafts[key].priced_microdollars,
            unpriced_tokens=drafts[key].unpriced_tokens,
            models=tuple(drafts[key].models),
        )
        for key in order
    )
