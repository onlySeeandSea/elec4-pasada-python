"""Splitting long lists into pages.

A page is read from the query string (?page=2&per_page=20). The repository counts the matching
rows, then fetches only that page with LIMIT and OFFSET, so a list of 900 trips sends 20 rows,
not 900. A page number past the end shows the last page instead of an empty table.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil

DEFAULT_PER_PAGE = 20
MAX_PER_PAGE = 100


@dataclass(frozen=True)
class PageRequest:
    page: int = 1
    per_page: int = DEFAULT_PER_PAGE

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.per_page


def _whole_number(value, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def read_page(args, per_page: int = DEFAULT_PER_PAGE, max_per_page: int = MAX_PER_PAGE) -> PageRequest:
    """Read ?page= and ?per_page= safely: bad or missing values fall back to page 1 and the default size."""
    page = max(1, _whole_number(args.get("page"), 1))
    size = _whole_number(args.get("per_page"), per_page)
    return PageRequest(page, max(1, min(size, max_per_page)))


@dataclass
class Page:
    items: list
    page: int
    per_page: int
    total: int
    extra: dict = field(default_factory=dict)

    @property
    def pages(self) -> int:
        return max(1, ceil(self.total / self.per_page))

    @property
    def has_prev(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.page < self.pages

    @property
    def first(self) -> int:
        """1-based position of the first row on this page (0 when the list is empty)."""
        return 0 if self.total == 0 else (self.page - 1) * self.per_page + 1

    @property
    def last(self) -> int:
        return min(self.total, self.page * self.per_page)

    def window(self, around: int = 2) -> list[int | None]:
        """Page numbers to show: the first, the last, and a few around the current one. None marks a gap."""
        keep = {1, self.pages} | set(range(self.page - around, self.page + around + 1))
        shown, previous = [], 0
        for n in sorted(k for k in keep if 1 <= k <= self.pages):
            if n - previous > 1:
                shown.append(n - 1 if n - previous == 2 else None)   # fill a gap of one page with the page itself
            shown.append(n)
            previous = n
        return shown

    def __iter__(self):
        return iter(self.items)

    def __len__(self):
        return len(self.items)

    def meta(self) -> dict:
        return {"page": self.page, "per_page": self.per_page, "total": self.total, "pages": self.pages,
                "has_prev": self.has_prev, "has_next": self.has_next}


def fetch_page(conn, select_sql: str, where: str, args: list, order_by: str, request: PageRequest,
               convert=dict) -> Page:
    """Count the rows that match, clamp the page to the last one, then fetch that page only."""
    total = conn.execute(f"SELECT COUNT(*) FROM ({select_sql} {where})", args).fetchone()[0]
    pages = max(1, ceil(total / request.per_page))
    page = min(request.page, pages)
    found = conn.execute(f"{select_sql} {where} ORDER BY {order_by} LIMIT ? OFFSET ?",
                         [*args, request.per_page, (page - 1) * request.per_page]).fetchall()
    return Page([convert(r) for r in found], page, request.per_page, total)
