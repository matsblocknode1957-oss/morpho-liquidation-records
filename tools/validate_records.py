"""Check episode record CSVs against SCHEMA.md.

Stdlib only, Python 3.10+. Times are 2026-11-08T21:48:03Z (+00:00 passes
too). Prints one line per problem to stderr; exit status 1 if any.
"""

import argparse
import csv
import re
import sys
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from typing import Final, NamedTuple, TextIO

ROOT: Final = Path(__file__).resolve().parent.parent
DATA: Final = ROOT / "data"
TEMPLATE: Final = DATA / "TEMPLATE.csv"
# data/ folders without episodes
OTHER_FORMATS: Final = frozenset(
    {"rwa-oracle-gaps", "oracle-vs-pool", "resupply", "liquidator-frontier-2026-12-04"}
)
NUMBER: Final = re.compile(r"-?[0-9]+(\.[0-9]+)?")
COUNT: Final = re.compile(r"[1-9][0-9]*")
UTC_TIME: Final = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(Z|\+00:00)", re.ASCII)
# sales and seizures are priced at different minutes
SLACK: Final = Decimal("1.01")

Check = Callable[[str], str | None]  # the problem, or None


def _time(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")


def _text(value: str) -> str | None:
    return None if value.strip() else "empty"


def _free_text(_value: str) -> None:
    """Anything goes."""


def _number(value: str) -> str | None:
    return None if NUMBER.fullmatch(value) else f"not a number: {value!r}"


def _amount(value: str) -> str | None:
    if value.startswith("-"):
        return f"negative: {value!r}"
    return _number(value)


def _count(value: str) -> str | None:
    if COUNT.fullmatch(value):
        return None
    return f"not a positive integer: {value!r}"


def _utc(value: str) -> str | None:
    problem = f"not like 2026-11-08T21:48:03Z: {value!r}"
    if not UTC_TIME.fullmatch(value):
        return problem
    try:
        _time(value)
    except ValueError:  # month 13 and the like
        return problem
    return None


def _one_of(*allowed: str) -> Check:
    def check(value: str) -> str | None:
        if value in allowed:
            return None
        return f"{value!r} not in {', '.join(allowed)}"

    return check


def _optional(check: Check) -> Check:
    def check_if_set(value: str) -> str | None:
        return check(value) if value else None

    return check_if_set


FIELDS: Final[Mapping[str, Check]] = {
    "chain": _text,
    "market_id": _text,
    "collateral_symbol": _text,
    "loan_symbol": _text,
    "sell_incentive_pts": _amount,
    "episode_start_utc": _utc,
    "episode_end_utc": _utc,
    "gap_minutes": _one_of("5", "15", "60"),
    "liquidation_count": _count,
    "seized_usd": _amount,
    "repaid_usd": _amount,
    "bad_debt_usd": _amount,
    "max_single_seizure_usd": _amount,
    "sold_pools_same_tx_usd": _amount,
    "sold_pools_later_usd": _amount,
    "sold_offpool_same_tx_usd": _amount,
    "offpool_price_vs_ref_pct": _optional(_amount),
    "pledged_back_usd": _amount,
    "peak_discount_1k_pct": _number,
    "depth_to_bonus_usd": _amount,
    "depth_measured_at_utc": _utc,
    "clears": _one_of("true", "false"),
    "reference_price_source": _text,
    "recovery_status": _one_of("recovered", "not_recovered", "unknown"),
    "recovered_within_min": _optional(_amount),
    "observed_until_utc": _optional(_utc),
    "notes": _free_text,
}

BUCKETS: Final = (
    "sold_pools_same_tx_usd",
    "sold_pools_later_usd",
    "sold_offpool_same_tx_usd",
    "pledged_back_usd",
)


class _Span(NamedTuple):
    market: str
    start: datetime
    end: datetime
    gap: timedelta
    line: int


def _timing(row: Mapping[str, str]) -> Iterator[str]:
    start = _time(row["episode_start_utc"])
    end = _time(row["episode_end_utc"])
    gap = timedelta(minutes=int(row["gap_minutes"]))
    if end < start:
        yield "episode_end_utc before episode_start_utc"
    if end - start > (int(row["liquidation_count"]) - 1) * gap:
        yield "too long for liquidation_count at gap_minutes"
    if _time(row["depth_measured_at_utc"]) > start:
        yield "depth_measured_at_utc after episode_start_utc"


def _money(row: Mapping[str, str]) -> Iterator[str]:
    seized = Decimal(row["seized_usd"])
    biggest = Decimal(row["max_single_seizure_usd"])
    depth = Decimal(row["depth_to_bonus_usd"])
    if sum(Decimal(row[name]) for name in BUCKETS) > seized * SLACK:
        yield "sale buckets exceed seized_usd"
    if biggest > seized:
        yield "max_single_seizure_usd exceeds seized_usd"
    if biggest * int(row["liquidation_count"]) < seized:
        yield "seized_usd exceeds max_single_seizure_usd x liquidation_count"
    if (row["clears"] == "true") != (depth >= biggest):
        yield "clears disagrees with depth_to_bonus_usd >= max seizure"
    offpool_sold = Decimal(row["sold_offpool_same_tx_usd"])
    if row["offpool_price_vs_ref_pct"] and not offpool_sold:
        yield "offpool_price_vs_ref_pct set without off-pool sales"


def _recovery(row: Mapping[str, str]) -> Iterator[str]:
    status = row["recovery_status"]
    minutes = row["recovered_within_min"]
    observed = row["observed_until_utc"]
    if status == "recovered":
        if not minutes:
            yield "recovered_within_min needed when recovered"
        if observed:
            yield "observed_until_utc must be blank when recovered"
    elif minutes:
        yield "recovered_within_min must be blank unless recovered"
    if status == "not_recovered" and not observed:
        yield "observed_until_utc needed when not_recovered"
    if observed and _time(observed) < _time(row["episode_end_utc"]):
        yield "observed_until_utc before episode_end_utc"


# cross-field rules; they run on rows whose cells are valid
RULES: Final = (_timing, _money, _recovery)


def _problems(row: Mapping[str, str]) -> list[str]:
    cells = [
        f"{name}: {problem}"
        for name, check in FIELDS.items()
        if (problem := check(row[name]))
    ]
    return cells or [problem for rule in RULES for problem in rule(row)]


def _span(row: Mapping[str, str], line: int) -> _Span:
    return _Span(
        row["market_id"],
        _time(row["episode_start_utc"]),
        _time(row["episode_end_utc"]),
        timedelta(minutes=int(row["gap_minutes"])),
        line,
    )


def _across_rows(spans: list[_Span]) -> Iterator[tuple[int, str]]:
    for span in spans:
        if span.market != spans[0].market:
            yield span.line, f"market_id differs from line {spans[0].line}"
    for before, after in pairwise(sorted(spans)):
        # either row's gap rules out a liquidation that close
        gap = max(before.gap, after.gap)
        if before.market == after.market and after.start - before.end <= gap:
            yield after.line, f"within gap_minutes of line {before.line}"


def _file_problems(file: TextIO, chain: str | None) -> Iterator[tuple[int, str]]:
    reader = csv.reader(file, strict=True)
    spans: list[_Span] = []
    try:
        if next(reader, None) != list(FIELDS):
            yield 1, f"header differs from {TEMPLATE.name}"
            return
        for cells in reader:
            if not cells:  # blank line
                continue
            if len(cells) != len(FIELDS):
                yield reader.line_num, "wrong number of cells"
                continue
            row = dict(zip(FIELDS, cells, strict=True))
            problems = _problems(row)
            if not problems and chain and row["chain"] != chain:
                problems.append(
                    f"chain: {row['chain']!r}, but the file is in data/{chain}/"
                )
            yield from ((reader.line_num, problem) for problem in problems)
            if not problems:
                spans.append(_span(row, reader.line_num))
    except csv.Error as error:
        yield reader.line_num, str(error)
    yield from _across_rows(spans)


def validate(path: Path) -> Iterator[str]:
    """Yield the problems of one CSV file as 'file:line: problem'."""
    folder = path.resolve().parent
    chain = folder.name if folder.parent == DATA else None
    try:
        with path.open(newline="", encoding="utf-8-sig") as file:
            for line, problem in _file_problems(file, chain):
                yield f"{path}:{line}: {problem}"
    except (OSError, UnicodeDecodeError) as error:
        yield f"{path}: {error}"


def main(argv: list[str]) -> int:
    """Check the given files, or every episode file under data/."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path)
    files = parser.parse_args(argv).files
    with TEMPLATE.open(newline="", encoding="utf-8-sig") as file:
        if next(csv.reader(file)) != list(FIELDS):
            print(f"FIELDS is out of date with {TEMPLATE}", file=sys.stderr)
            return 2
    paths = files or sorted(
        path for path in DATA.glob("*/*.csv") if path.parent.name not in OTHER_FORMATS
    )
    failed = False
    for path in paths:
        for problem in validate(path):
            print(problem, file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
