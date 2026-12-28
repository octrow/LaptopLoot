"""Finding #6: a slow next page must not end the run early, and a real stop must be logged. Fake page, no browser."""

import asyncio
from types import SimpleNamespace

import pytest
from loguru import logger
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from modules import web_scraping


class FakeLocator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    @property
    def first(self):
        return self

    async def is_visible(self):
        return self.page.has_next

    async def is_enabled(self):
        return self.page.next_enabled

    async def get_attribute(self, name):
        return self.page.aria_disabled if name == "aria-disabled" else None

    async def click(self):
        self.page.clicks += 1
        self.page.url = "https://ebay.test/?_pgn=2"

    async def wait_for(self, state=None):
        if not self.page.has_listings:
            raise PlaywrightTimeoutError("no listings")


class FakePage:
    """The network never goes idle, as on a page with ads."""

    def __init__(self, has_next=True, next_enabled=True, has_listings=True, aria_disabled=None):
        self.aria_disabled = aria_disabled
        self.url, self.clicks = "https://ebay.test/?_pgn=1", 0
        self.has_next, self.next_enabled, self.has_listings = has_next, next_enabled, has_listings

    def locator(self, selector):
        return FakeLocator(self, selector)

    async def wait_for_load_state(self, *args, **kwargs):
        raise PlaywrightTimeoutError("network is never idle")

    async def wait_for_url(self, matches, wait_until=None):
        assert matches(self.url)


@pytest.fixture
def warnings(monkeypatch):
    async def no_sleep(_seconds):
        pass

    monkeypatch.setattr(web_scraping.asyncio, "sleep", no_sleep)
    seen = []
    sink = logger.add(seen.append, level="WARNING", format="{message}")
    yield seen
    logger.remove(sink)


def go(page):
    return asyncio.run(web_scraping.navigate_to_next_page(page))


def test_busy_network_does_not_stop_pagination(warnings):
    assert go(FakePage()) is True
    assert warnings == []


def test_page_without_listings_stops_with_a_warning(warnings):
    assert go(FakePage(has_listings=False)) is False
    assert "later pages are NOT scraped" in warnings[0] and "_pgn=2" in warnings[0]


@pytest.mark.parametrize("last", [{"has_next": False}, {"next_enabled": False}, {"aria_disabled": "true"}])
def test_last_page_stops_quietly_without_a_click(warnings, last):
    page = FakePage(**last)
    assert go(page) is False
    assert page.clicks == 0 and warnings == []


@pytest.mark.parametrize(("pages", "scraped", "moves"), [(0, 0, 0), (1, 1, 0), (2, 2, 1), (None, 3, 3)])
def test_no_move_past_the_last_requested_page(monkeypatch, pages, scraped, moves):
    seen = {"scraped": 0, "moves": 0}

    async def search(*_args):
        pass

    async def scrape(_page, _on_row):
        seen["scraped"] += 1
        return [seen["scraped"]]

    async def move(_page):
        seen["moves"] += 1
        return seen["moves"] < 3  # the site has 3 pages

    monkeypatch.setattr(web_scraping, "search_ebay", search)
    monkeypatch.setattr(web_scraping, "scrape_page", scrape)
    monkeypatch.setattr(web_scraping, "navigate_to_next_page", move)

    rows = asyncio.run(web_scraping.scrape_ebay_listings(None, "q", SimpleNamespace(pages=pages), None))

    assert len(rows) == scraped and seen == {"scraped": scraped, "moves": moves}
