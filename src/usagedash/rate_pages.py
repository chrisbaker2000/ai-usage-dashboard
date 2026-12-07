"""Read the standard short-prompt rates out of each vendor's pricing page, given as markdown.

The page text is untrusted input. The Claude and xAI readers each find one table by its exact
heading row; the OpenAI reader reads every standard model table, each by its heading names. A
reader takes only cells of the shape it expects and refuses the page otherwise: a page whose
layout changed is a ``ProviderSchemaError``, never a guess. No error here quotes the page.

What each reader takes, as seen on 2026-11-10 (Gemini on 2026-11-16):

- Claude: the table headed ``Name | Input | Output | 5m writes | 1h writes | Hits and refreshes``.
  The cache write is the 5-minute price. A row that continues the model above it (Haiku 5.5's
  price above 100,000 prompt tokens) starts with a price and is not read. A model is named
  ``Claude Fable 5.2`` and stored as ``claude-fable-5-2``.
- OpenAI: every table under the tab label ``Standard``. Each must be one of the tables that label
  carried on 2026-11-10, told by its heading row (the first row that is not the ``Prompt caching``
  group row), or the page is refused. The images and fine-tuning tables are known by their whole
  heading sets (``Model | Modality | …`` and ``Model | Training | …``) and are not read. A model
  table must hold ``Model``, ``Input``, and ``Output``, may hold ``Category``, ``Cached input``,
  ``30m write``, and ``12h write``, and may hold nothing else and no name twice: a renamed cache
  heading would otherwise be stored as no cache price. Nothing about a table under that label is
  inferred from the headings being checked, so no renaming makes one pass unread. The cache write
  is the 30-minute price. Batch, Flex, Fast, and Ultrafast tables carry their own labels and are
  not read. Two further lines name a model table that is not the standard rate: the sentence that
  introduces GPT-6.2's temporary Ultrafast price, and ``GPT-6.2 list rates`` (both seen 2026-11-26).
  A table with a model table's headings under any other label refuses the page, because that is
  what a standard table whose label line changed looks like. A later model in one category omits
  the category cell; that row is read only when it then starts with the model id.
- xAI: the text table headed ``Input | Cached | Output | Input | Cached | Output``, under the group
  row ``Model | Context | Short context | Long context``, which is required because it alone says
  the first three prices are the short-context ones. It publishes no cache-write price.

Gemini: standard paid text-token rates from each general-purpose model section. Explicit
promotion dates select the price on the check date; modality and prompt-length labels select
text and short prompts. Storage prices and specialized products (media, embeddings, robotics,
and the Decisions API) are excluded. Unknown price wording refuses the page rather than
selecting the first amount. A general-purpose section whose feature names changed still
refuses the page.

For Claude, OpenAI, and xAI, below a table's heading row, only two kinds of row are passed over:
Claude's ``Additional models`` label, and its longer-prompt row directly under a model. Every other
row must have one cell for each column and name exactly one model, except an OpenAI category
continuation, which is one cell short and starts with the model id. A table line must be delimited
at both ends, or the page is refused. A run of table lines must open with a heading row and a delimiter row, so a
table cut in two by a blank line refuses the page too. Rows above the heading row (the page's own
group headings) are not read, except xAI's group row, and a row made only of dashes is a delimiter
wherever it is. The rule is strict because
passing over anything else would leave a model's rate as it was while the page was reported as read.
What no reader can tell is a model the page leaves out altogether; that is a model the vendor no
longer lists, and it keeps the rate it has.
"""

import re
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise

from usagedash.errors import ProviderSchemaError
from usagedash.models import Provider
from usagedash.pricing import Rates, rates_from_usd

MAX_PAGE_CHARACTERS = 2_000_000
"""The longest page read. The observed vendor pages are far below this bound."""
MAX_PLAUSIBLE_RATE = 10_000 * 1_000_000
"""Ten thousand dollars a million tokens, in microdollars: no listed model is within a tenth of it."""

_CELL_BREAK = re.compile(r"(?<!\\)\|")
_SEPARATOR_CELL = re.compile(r":?-{3,}:?")
# Why the amount may not run on into a digit, a point, or a comma: "$5.0000001" and "$1,000" would
# otherwise be read as their first part. Six decimals is one microdollar, the finest price stored.
_DOLLARS = re.compile(r"\$([0-9]{1,6}(?:\.[0-9]{1,6})?)(?![0-9.,])")
_BLANK_PRICE = frozenset({"", "-"})
_DOLLAR_SIGN = "$"
_LINK_TEXT = re.compile(r"\[([^\]]+)\]\(")
_MODEL_ID = re.compile(r"[a-z0-9][a-z0-9.-]{0,62}")
_CLAUDE_NAME = re.compile(r"Claude ([A-Z][a-z]+) ([0-9]{1,2}(?:\.[0-9]{1,2})?)(?![0-9.])")

_CLAUDE_HEADER = ("Name", "Input", "Output", "5m writes", "1h writes", "Hits and refreshes")
_CLAUDE_SECTION_LABELS = frozenset({"Additional models"})
_PRIVATE_USE = "Co"
"""The Unicode category of a character a font assigns its own glyph to, as an icon font does."""
_CLAUDE_LONG_PROMPT = re.compile(r"\$[0-9.]+\s*/\s*MTok\s*for prompts over ")
_XAI_HEADER = ("Input", "Cached", "Output", "Input", "Cached", "Output")
_XAI_GROUPS = ("Model", "Context", "Short context", "Long context")
"""The row above ``_XAI_HEADER``. It alone says which three prices are the short-context ones."""
_XAI_ROW_CELLS = 8
_OPENAI_LABEL = "Standard"
_OPENAI_OTHER_TIERS = frozenset({"Batch", "Fast", "Flex", "Ultrafast"})
"""The labels the page puts above its other tiers' model tables. Those tables are not read.

``Flex`` was added on the page read 2026-11-26. Batch, Fast, and Ultrafast were already there
on 2026-11-10.
"""
_OPENAI_OTHER_RATE_CAPTIONS = frozenset(
    {
        "GPT-6.2 list rates",
        "For GPT-6.2 Astra and GPT-6.2 Sol, Ultrafast costs 3 times the Standard rate through "
        "February 28, 2027, and 6 times the Standard rate starting March 1, 2027 (Pacific time).",
    }
)
"""Lines directly above a model table that is not a tier tab and not the standard rate.

Seen 2026-11-26. The sentence introduces GPT-6.2's temporary Ultrafast price, and
``GPT-6.2 list rates`` introduces the later Ultrafast list price. Both tables repeat the
standard heading row. An unknown label there refuses the page, so no OpenAI rate is stored.
"""
_OPENAI_UNREAD_LABELS = _OPENAI_OTHER_TIERS | _OPENAI_OTHER_RATE_CAPTIONS
_OPENAI_MODEL_COLUMN = "Model"
_OPENAI_REQUIRED = frozenset({_OPENAI_MODEL_COLUMN, "Input", "Output"})
_OPENAI_SHARED_COLUMNS = frozenset({_OPENAI_MODEL_COLUMN, "Input", "Output", "Cached input"})
_OPENAI_OTHER_PRODUCT_TABLES = frozenset({_OPENAI_SHARED_COLUMNS | {"Modality"}, _OPENAI_SHARED_COLUMNS | {"Training"}})
"""The heading sets of the standard tables for images and fine-tuning, as the page carried them on 2026-11-10."""
_WHOLE_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_OPENAI_GROUP_ROW = ("", "Prompt caching")
"""The row the page puts above a model table's heading row. It names no column that is read."""
_OPENAI_KNOWN = _OPENAI_REQUIRED | {"Category", "Cached input", "30m write", "12h write"}
"""Every heading a standard model table carried on 2026-11-10. One with any other is refused."""
_OPENAI_CACHE_READ = "Cached input"
_OPENAI_CACHE_WRITE = "30m write"


@dataclass(frozen=True, slots=True)
class _Table:
    """One markdown table: the line of text before it, and its rows without the separator rows."""

    label: str
    rows: tuple[tuple[str, ...], ...]


def _cells(line: str) -> tuple[str, ...] | None:
    """Return a table line's cells, or None when the line is not a table line."""
    text = line.strip()
    if len(text) < 2 or not text.startswith("|") or not text.endswith("|"):
        return None
    return tuple(cell.strip() for cell in _CELL_BREAK.split(text[1:-1]))


def _is_broken_table_line(text: str, follows_a_table_row: bool) -> bool:
    """Report whether a line that is not a table line looks like one that lost part of itself.

    That is a line delimited at one end only, or a line holding a cell break directly under a table
    row. Read as ordinary text it would end the table there, and the rows from it on would be left
    out of a page that was then reported as read.
    """
    if text.startswith("|") or (text.endswith("|") and not text.endswith("\\|")):
        return True
    return follows_a_table_row and _CELL_BREAK.search(text) is not None


def _tables(markdown: str) -> Iterator[_Table]:
    """Yield each table of the page.

    Raises:
        ProviderSchemaError: if a line is a table line that lost a delimiter (``_is_broken_table_line``),
            or a run of table lines does not open as a table does (``_rows_of``).
    """
    label = ""
    block: list[tuple[tuple[str, ...], bool]] = []
    for line in [*markdown.split("\n"), ""]:
        cells = _cells(line)
        if cells is not None:
            block.append((cells, all(_SEPARATOR_CELL.fullmatch(cell) for cell in cells)))
            continue
        follows_a_table_row = any(not is_delimiter for _, is_delimiter in block)
        if _is_broken_table_line(line.strip(), follows_a_table_row):
            raise ProviderSchemaError("a pricing page has a table row that is not delimited at both ends")
        if block:
            yield _Table(label, _rows_of(block))
            block = []
        if line.strip():
            label = line.strip()


def _rows_of(block: Sequence[tuple[tuple[str, ...], bool]]) -> tuple[tuple[str, ...], ...]:
    """Return the rows of one run of table lines, without its delimiter rows.

    Why a run must open with a heading row and then a delimiter row, as every markdown table does: a
    table cut in two by a blank line, or by a row that lost both of its delimiters, leaves its later
    rows as a run with no heading. No reader would find a heading row in it, so those models would
    keep their rates while the page was reported as read.

    Raises:
        ProviderSchemaError: if the run does not open that way.
    """
    opens_as_a_table = len(block) >= 2 and not block[0][1] and block[1][1]
    if not opens_as_a_table:
        raise ProviderSchemaError("a pricing page has table rows outside a table")
    return tuple(cells for cells, is_delimiter in block if not is_delimiter)


def _price(cell: str) -> str | None:
    """Return the one dollar amount a price cell states, or None for the vendor's blank.

    The cell starts with the amount and may say more after it (``$0.10/ MTokfor prompts up to 100,000
    tokens``), but it may not state a second amount.

    Raises:
        ProviderSchemaError: if the cell is neither a blank nor text that starts with a dollar amount,
            or it holds a second dollar sign.
    """
    if cell in _BLANK_PRICE:
        return None
    amount = _DOLLARS.match(cell)
    if amount is None:
        raise ProviderSchemaError("a pricing page has a price cell that is not a dollar amount")
    # Why a second amount refuses the cell: a cell that prices a promotion and what follows it, or one
    # amount per modality or prompt length, would otherwise be stored as whichever amount came first.
    if cell.count(_DOLLAR_SIGN) != 1:
        raise ProviderSchemaError("a pricing page has a price cell that states more than one amount")
    return amount.group(1)


def _rates(input_cell: str, cache_read_cell: str, cache_write_cell: str, output_cell: str) -> Rates:
    """Build one model's rates from its cells and refuse a rate no vendor would publish.

    Raises:
        ProviderSchemaError: if input or output is blank, a cell is not a price, a price is zero or
            above ``MAX_PLAUSIBLE_RATE``, or a cache hit costs more than input.
    """
    input_usd, output_usd = _price(input_cell), _price(output_cell)
    if input_usd is None or output_usd is None:
        raise ProviderSchemaError("a pricing page lists a model with no input or output price")
    # Why this cannot be refused as a price: ``_price`` passes only a non-negative amount of at most
    # six decimals, which is a whole number of microdollars.
    rates = rates_from_usd(input_usd, _price(cache_read_cell), _price(cache_write_cell), output_usd)
    stated = [rate for rate in (rates.input, rates.cache_read, rates.cache_write, rates.output) if rate is not None]
    if any(not 0 < rate <= MAX_PLAUSIBLE_RATE for rate in stated):
        raise ProviderSchemaError("a pricing page has a price that is zero or implausibly large")
    if rates.cache_read is not None and rates.input is not None and rates.cache_read > rates.input:
        raise ProviderSchemaError("a pricing page prices a cache hit above input")
    return rates


def _collected(models: Sequence[tuple[str, Rates]]) -> dict[str, Rates]:
    """Return the models by id.

    Raises:
        ProviderSchemaError: if none was read, or one model is listed with two different rates.
    """
    rates_by_model: dict[str, Rates] = {}
    for model, rates in models:
        if rates_by_model.setdefault(model, rates) != rates:
            raise ProviderSchemaError("a pricing page lists one model with two different rates")
    if not rates_by_model:
        raise ProviderSchemaError("a pricing page's rate table lists no model")
    return rates_by_model


def _is_section_label(row: tuple[str, ...], labels: frozenset[str]) -> bool:
    """Report whether a row is one of the one-cell labels this vendor's table is known to hold.

    Why by its text and not by its width alone: a model row that lost every price cell is one cell too.
    An icon drawn from a font's private-use characters is not part of the text: the live Claude label
    is U+F003 followed by ``Additional models`` (seen 2026-11-10).
    """
    if len(row) != 1:
        return False
    text = "".join(character for character in row[0] if unicodedata.category(character) != _PRIVATE_USE)
    return text.strip() in labels


def _require_width(row: tuple[str, ...], width: int) -> None:
    """Refuse a model row that does not have one cell per column.

    Why refused and not skipped: a row that lost or gained a cell is a model whose rate would
    silently stay as it was while the page was reported as read.

    Raises:
        ProviderSchemaError: if the row has another number of cells.
    """
    if len(row) != width:
        raise ProviderSchemaError("a pricing page has a rate row without one cell for each column")


def _rows_after(table: _Table, header: tuple[str, ...]) -> tuple[tuple[str, ...], ...]:
    return table.rows[table.rows.index(header) + 1 :]


def _only_table_with(markdown: str, header: tuple[str, ...]) -> _Table:
    """Return the one table that has ``header`` as a row.

    Raises:
        ProviderSchemaError: if no table has it, or more than one does.
    """
    found = [table for table in _tables(markdown) if header in table.rows]
    if len(found) != 1:
        raise ProviderSchemaError("a pricing page does not have exactly one table with the expected rate columns")
    return found[0]


def _one_claude_model(cell: str) -> str:
    """Return the id of the one model a Claude name cell names.

    Why a second name refuses the row: ``Claude Opus 5 / Claude Opus 4.8`` in one cell, as the page's
    fast-mode table writes it, would otherwise be stored as the first model while the second kept its
    old rate. The same name twice, in an image's text and in the link, is one model.

    Raises:
        ProviderSchemaError: if the cell names no model, or more than one.
    """
    named = {(name.group(1).lower(), name.group(2)) for name in _CLAUDE_NAME.finditer(cell)}
    if not named:
        raise ProviderSchemaError("the Claude pricing page has a rate row that names no model")
    if len(named) != 1:
        raise ProviderSchemaError("the Claude pricing page has a rate row that names more than one model")
    ((family, version),) = named
    return f"claude-{family}-{version.replace('.', '-')}"


def read_claude_rates(markdown: str) -> dict[str, Rates]:
    """Read Claude's standard rates. See the module docstring for what is taken.

    Raises:
        ProviderSchemaError: if the page does not have the expected table, or a row of it does not
            name a model or state its prices.
    """
    models: list[tuple[str, Rates]] = []
    follows_a_model = False
    for row in _rows_after(_only_table_with(markdown, _CLAUDE_HEADER), _CLAUDE_HEADER):
        if _is_section_label(row, _CLAUDE_SECTION_LABELS):
            follows_a_model = False
            continue
        # Why only under a model, at one cell fewer, and saying so: a model row that lost its name
        # also starts with a price, and must be refused, not taken for the longer-prompt row.
        if follows_a_model and len(row) == len(_CLAUDE_HEADER) - 1 and _CLAUDE_LONG_PROMPT.match(row[0]):
            follows_a_model = False
            continue
        follows_a_model = True
        _require_width(row, len(_CLAUDE_HEADER))
        models.append((_one_claude_model(row[0]), _rates(row[1], row[5], row[3], row[2])))
    return _collected(models)


def _heading_text(cell: str) -> str:
    """Return a heading cell's text: the link text when the whole cell is one link, the cell otherwise."""
    link = _WHOLE_LINK.fullmatch(cell)
    return cell if link is None else link.group(1)


def _openai_header(table: _Table) -> tuple[str, ...] | None:
    """Return the column-heading row of a standard text-token table, or None for a table that is not read.

    The heading row is the first row that is not the ``Prompt caching`` group row. Under the standard
    label a table is read when that row is a model table's, and passed over when it is exactly
    another product's (``_OPENAI_OTHER_PRODUCT_TABLES``: images, fine-tuning). Under another label a
    table is passed over.

    Why every table under the standard label must be a known one: deciding which tables to check by
    the headings being checked let a table whose ``Model`` and ``Input`` headings were both renamed
    pass as some other table, unread, while the page was reported as read.

    Raises:
        ProviderSchemaError: if a table under the standard label is neither a model table nor another
            product's: it lacks a model, input, or output column, repeats a heading, or has a heading
            that is not in ``_OPENAI_KNOWN``. Reading it with a renamed cache heading would store its
            models with no cache price.
        ProviderSchemaError: if a table with a model table's headings is under a label that is neither
            the standard one, another tier's (``_OPENAI_OTHER_TIERS``), nor a known non-standard
            caption (``_OPENAI_OTHER_RATE_CAPTIONS``).
    """
    below_the_group_row = [row for row in table.rows[:2] if row != _OPENAI_GROUP_ROW]
    heading = below_the_group_row[0] if below_the_group_row else ()
    names = set(heading)
    has_no_repeat = len(names) == len(heading)
    # Why the whole heading set and not the one column that marks the product: a text table that
    # gained a Modality column would otherwise be passed over while the page was reported as read.
    # The images table links one of its headings, so a heading that is a link counts as its text.
    plain = frozenset(_heading_text(cell) for cell in heading)
    is_another_products = len(plain) == len(heading) and plain in _OPENAI_OTHER_PRODUCT_TABLES
    # Why a repeated heading is refused: the later column would be read under the earlier one's name.
    is_model_table = has_no_repeat and _OPENAI_REQUIRED <= names <= _OPENAI_KNOWN
    if table.label == _OPENAI_LABEL:
        if is_another_products:
            return None
        if not is_model_table:
            raise ProviderSchemaError("the OpenAI pricing page has a standard rate table without the expected columns")
        return heading
    # Why a model table under an unknown label is refused: a standard table whose label line was
    # reworded, or pushed away by a sentence put under it, would otherwise be passed over.
    if is_model_table and table.label not in _OPENAI_UNREAD_LABELS:
        raise ProviderSchemaError("the OpenAI pricing page has a rate table under a label that is not a known tier")
    return None


def _openai_model_row(row: tuple[str, ...], header: tuple[str, ...]) -> tuple[str, ...]:
    """Return one model row with one cell per column.

    A category that covers several models is stated on the first of them. Firecrawl leaves that
    cell off the later rows, so those rows are one cell short and start with the model id. Only
    that shape is filled back in. A short row that does not start with a model id, or a short row
    in a table whose first column is not ``Category``, is a dropped cell and is refused.

    Raises:
        ProviderSchemaError: if the row does not have one cell per column and is not that
            category continuation.
    """
    if len(row) == len(header):
        return row
    category_continues = (
        bool(header)
        and header[0] == "Category"
        and len(row) == len(header) - 1
        and _MODEL_ID.fullmatch(row[0]) is not None
    )
    if category_continues:
        return ("", *row)
    raise ProviderSchemaError("a pricing page has a rate row without one cell for each column")


def read_openai_rates(markdown: str) -> dict[str, Rates]:
    """Read OpenAI's standard rates. See the module docstring for what is taken.

    Raises:
        ProviderSchemaError: if the page has no standard text-token table, or a row of one does not
            name a model or state its prices.
    """
    models: list[tuple[str, Rates]] = []
    for table in _tables(markdown):
        header = _openai_header(table)
        if header is None:
            continue
        column = {name: index for index, name in enumerate(header)}
        for row in _rows_after(table, header):
            aligned = _openai_model_row(row, header)
            model = aligned[column["Model"]]
            if _MODEL_ID.fullmatch(model) is None:
                raise ProviderSchemaError("the OpenAI pricing page has a rate row that names no model")
            cache_read = aligned[column[_OPENAI_CACHE_READ]] if _OPENAI_CACHE_READ in column else ""
            cache_write = aligned[column[_OPENAI_CACHE_WRITE]] if _OPENAI_CACHE_WRITE in column else ""
            models.append((model, _rates(aligned[column["Input"]], cache_read, cache_write, aligned[column["Output"]])))
    return _collected(models)


def read_xai_rates(markdown: str) -> dict[str, Rates]:
    """Read xAI's short-context text rates. See the module docstring for what is taken.

    Raises:
        ProviderSchemaError: if the page does not have the expected table, or a row of it does not
            name a model or state its prices.
    """
    models: list[tuple[str, Rates]] = []
    table = _only_table_with(markdown, _XAI_HEADER)
    heading = table.rows.index(_XAI_HEADER)
    # Why the row above is required: the heading row names Input, Cached, and Output twice, and only
    # the group row says the first three are the short-context prices. Groups in another order would
    # otherwise store the long-context prices as the standard rate.
    if heading == 0 or table.rows[heading - 1] != _XAI_GROUPS:
        raise ProviderSchemaError("the xAI pricing page does not group its rate columns as expected")
    for row in table.rows[heading + 1 :]:
        _require_width(row, _XAI_ROW_CELLS)
        link = _LINK_TEXT.match(row[0])
        if link is None or _MODEL_ID.fullmatch(link.group(1)) is None:
            raise ProviderSchemaError("the xAI pricing page has a rate row that names no model")
        # Why a second link refuses the row: the page's batch table lists several models in one cell,
        # and a rate row written that way would be stored as its first model only.
        if len(_LINK_TEXT.findall(row[0])) != 1:
            raise ProviderSchemaError("the xAI pricing page has a rate row that names more than one model")
        models.append((link.group(1), _rates(row[2], row[3], "", row[4])))
    return _collected(models)


_GEMINI_HEADER = ("Feature", "Free Tier", "Paid Tier, per 1M tokens in USD")
_GEMINI_MODEL_LINK = re.compile(r"\[`(gemini-[a-z0-9.-]+)`\]\(https://[^)]+\)")
_GEMINI_SPECIALIZED = re.compile(
    r"(?:^|-)(?:omni|live|audio|transcribe|tts|image|embedding|robotics|banana|decision)(?:-|$)"
)
_GEMINI_AMOUNT = re.compile(r"\$([0-9]{1,6}(?:\.[0-9]{1,6})?)(?![0-9.]|,[0-9])")
_GEMINI_DATE = re.compile(r" (through|starting) ([A-Z][a-z]+ [0-9]{1,2}, [0-9]{4})\.")
_GEMINI_MODALITY = re.compile(r" \((text|audio|image|video)(?:\s*/\s*(?:text|audio|image|video))*\)")
_GEMINI_PROMPT = re.compile(r", prompts (<=|>) 200k(?: tokens)?")
_GEMINI_STORAGE = re.compile(r" / 1,000,000 tokens per hour \(storage price\)")


def _gemini_price(cell: str, on: date, *, cache: bool = False) -> str:
    candidates: list[tuple[str, date, date]] = []
    for segment in re.split(r"<br\s*/?>", cell):
        segment = segment.strip()
        if cache and segment == "Implicit caching only (explicit caching is not supported).":
            continue
        amount = _GEMINI_AMOUNT.match(segment)
        if amount is None:
            raise ProviderSchemaError("the Gemini pricing page has an unsupported price clause")
        value = rates_from_usd(amount.group(1), None, None, amount.group(1)).input
        if value is None or not 0 < value <= MAX_PLAUSIBLE_RATE:
            raise ProviderSchemaError("the Gemini pricing page has a price that is zero or implausibly large")
        rest = segment[amount.end() :]
        storage = _GEMINI_STORAGE.match(rest) if cache else None
        if storage is not None:
            rest = rest[storage.end() :]
        modality = _GEMINI_MODALITY.match(rest)
        if modality is not None:
            rest = rest[modality.end() :]
        prompt = _GEMINI_PROMPT.match(rest)
        if prompt is not None:
            rest = rest[prompt.end() :]
        since, until = date.min, date.max
        period = _GEMINI_DATE.fullmatch(rest)
        if period is not None:
            try:
                boundary = datetime.strptime(period.group(2), "%B %d, %Y").date()
            except ValueError:
                raise ProviderSchemaError("the Gemini pricing page has an invalid promotion date") from None
            if period.group(1) == "through":
                until = boundary
            else:
                since = boundary
        elif rest:
            raise ProviderSchemaError("the Gemini pricing page has an unsupported price qualifier")
        if storage or (modality and "text" not in modality.group()) or (prompt and prompt.group(1) == ">"):
            continue
        candidates.append((amount.group(1), since, until))
    ordered = sorted(candidates, key=lambda item: item[1])
    if not ordered or ordered[0][1] != date.min or ordered[-1][2] != date.max:
        raise ProviderSchemaError("the Gemini pricing page has an incomplete text price schedule")
    for previous, current in pairwise(ordered):
        if previous[2] == date.max or previous[2] + timedelta(days=1) != current[1]:
            raise ProviderSchemaError("the Gemini pricing page has overlapping or missing text prices")
    active = [amount for amount, since, until in ordered if since <= on <= until]
    if len(active) != 1:
        raise ProviderSchemaError("the Gemini pricing page has no unique active text price")
    return "$" + active[0]


def read_gemini_rates(markdown: str, *, on: date | None = None) -> dict[str, Rates]:
    """Read general-purpose Gemini standard text rates effective on the UTC check date.

    Decisions API, media, embedding, and robotics sections are left out. A general-purpose
    section whose text-token features are missing or renamed refuses the page.

    Raises:
        ProviderSchemaError: if a model section, table, or price has an unsupported or ambiguous shape.
    """
    check_date = datetime.now(UTC).date() if on is None else on
    models: list[tuple[str, Rates]] = []
    for section in re.split(r"(?m)^## ", markdown)[1:]:
        identifiers = set(_GEMINI_MODEL_LINK.findall(section.split("\n\n", 2)[1])) if "\n\n" in section else set()
        if not identifiers:
            if section.startswith("Gemini "):
                raise ProviderSchemaError("the Gemini pricing page has a model section without model identifiers")
            continue
        if all(_GEMINI_SPECIALIZED.search(model) for model in identifiers):
            continue
        if any(_GEMINI_SPECIALIZED.search(model) for model in identifiers):
            raise ProviderSchemaError("the Gemini pricing page mixes text and specialized models")
        tables = list(_tables(section))
        standard = [table for table in tables if table.label == "Standard"]
        if len(standard) != 1 or standard[0].rows[0] != _GEMINI_HEADER:
            raise ProviderSchemaError("the Gemini pricing page has no unique standard token table")
        features: dict[str, str] = {}
        for row in standard[0].rows[1:]:
            _require_width(row, 3)
            if row[0] in features:
                raise ProviderSchemaError("the Gemini pricing page repeats a feature")
            features[row[0]] = row[2]
        inputs = [
            value for name, value in features.items() if name in {"Input price", "Input price (text, image, video)"}
        ]
        outputs = [value for name, value in features.items() if name == "Output price (including thinking tokens)"]
        if len(inputs) != 1 or len(outputs) != 1 or "Context caching price" not in features:
            raise ProviderSchemaError("the Gemini pricing page lacks expected text token features")
        rates = _rates(
            _gemini_price(inputs[0], check_date),
            _gemini_price(features["Context caching price"], check_date, cache=True),
            "",
            _gemini_price(outputs[0], check_date),
        )
        models.extend((model, rates) for model in sorted(identifiers))
    return _collected(models)


@dataclass(frozen=True, slots=True)
class RatePage:
    """Where one vendor publishes its rates, and the reader for that page."""

    url: str
    read: Callable[[str], dict[str, Rates]]


RATE_PAGES: Mapping[Provider, RatePage] = {
    Provider.CLAUDE: RatePage("https://platform.claude.com/docs/en/about-claude/pricing", read_claude_rates),
    Provider.CODEX: RatePage("https://developers.openai.com/api/docs/pricing", read_openai_rates),
    Provider.GROK: RatePage("https://docs.x.ai/developers/pricing", read_xai_rates),
    Provider.GEMINI: RatePage("https://aistudio.google.com/docs/pricing", read_gemini_rates),
}


def read_rates(provider: Provider, markdown: str, *, on: date | None = None) -> dict[str, Rates]:
    """Read one vendor's rates from its pricing page.

    Raises:
        ProviderSchemaError: if the vendor has no reader, the page is
            longer than ``MAX_PAGE_CHARACTERS``, or its reader refuses it.
    """
    page = RATE_PAGES.get(provider)
    if page is None:
        raise ProviderSchemaError("no pricing page is read for this vendor")
    if len(markdown) > MAX_PAGE_CHARACTERS:
        raise ProviderSchemaError("a pricing page is longer than any pricing page read so far")
    return read_gemini_rates(markdown, on=on) if provider is Provider.GEMINI else page.read(markdown)
