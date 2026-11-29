"""Unit tests for splitting lists into pages (no Flask, no seed data)."""
import sqlite3
import unittest

from pasada.pagination import MAX_PER_PAGE, Page, PageRequest, fetch_page, read_page


class ReadPageTest(unittest.TestCase):
    def test_defaults_and_bad_values(self):
        self.assertEqual(read_page({}), PageRequest(1, 20))
        self.assertEqual(read_page({"page": "abc", "per_page": "x"}), PageRequest(1, 20))
        self.assertEqual(read_page({"page": "-3", "per_page": "0"}), PageRequest(1, 1))
        self.assertEqual(read_page({"page": " 4 ", "per_page": "5000"}), PageRequest(4, MAX_PER_PAGE))
        self.assertEqual(read_page({}, per_page=10), PageRequest(1, 10))
        self.assertEqual(PageRequest(3, 25).offset, 50)


class PageTest(unittest.TestCase):
    def test_counts(self):
        p = Page(list(range(20)), page=2, per_page=20, total=45)
        self.assertEqual((p.pages, p.first, p.last, p.has_prev, p.has_next), (3, 21, 40, True, True))
        last = Page([1] * 5, page=3, per_page=20, total=45)
        self.assertEqual((last.first, last.last, last.has_next), (41, 45, False))
        empty = Page([], page=1, per_page=20, total=0)
        self.assertEqual((empty.pages, empty.first, empty.last, empty.has_prev, empty.has_next), (1, 0, 0, False, False))

    def test_window_shows_ends_and_neighbours(self):
        self.assertEqual(Page([], 1, 10, 30).window(), [1, 2, 3])
        self.assertEqual(Page([], 1, 10, 200).window(), [1, 2, 3, None, 20])
        self.assertEqual(Page([], 10, 10, 200).window(), [1, None, 8, 9, 10, 11, 12, None, 20])
        self.assertEqual(Page([], 4, 10, 200).window(), [1, 2, 3, 4, 5, 6, None, 20])   # a gap of one page shows that page
        self.assertEqual(Page([], 20, 10, 200).window(), [1, None, 18, 19, 20])

    def test_meta(self):
        self.assertEqual(Page([1], 1, 1, 3).meta(),
                         {"page": 1, "per_page": 1, "total": 3, "pages": 3, "has_prev": False, "has_next": True})


class FetchPageTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, kind TEXT)")
        self.conn.executemany("INSERT INTO t (kind) VALUES (?)", [("a" if i % 3 else "b",) for i in range(1, 51)])

    def tearDown(self):
        self.conn.close()

    def test_pages_do_not_overlap_and_cover_everything(self):
        seen = []
        for n in range(1, 5):
            page = fetch_page(self.conn, "SELECT * FROM t", "", [], "id", PageRequest(n, 15))
            seen += [r["id"] for r in page]
        self.assertEqual(seen, list(range(1, 51)))

    def test_filter_and_page_past_the_end(self):
        page = fetch_page(self.conn, "SELECT * FROM t", "WHERE kind = ?", ["b"], "id DESC", PageRequest(99, 5))
        self.assertEqual(page.total, 16)
        self.assertEqual(page.page, 4)               # clamped to the last page
        self.assertEqual([r["id"] for r in page], [3])

    def test_empty(self):
        page = fetch_page(self.conn, "SELECT * FROM t", "WHERE kind = ?", ["z"], "id", PageRequest(3, 5))
        self.assertEqual((page.total, page.page, page.items), (0, 1, []))


if __name__ == "__main__":
    unittest.main()
