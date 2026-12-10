"""Findings #1, #2, #12 of docs/plans/2026-11-05-logic-map-fixes.md, with a fake page (no browser, no network)."""

import asyncio
from types import SimpleNamespace

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from modules import web_scraping
from modules.data_extraction import extract_prices, price_patterns


class FakeLocator:
    """Like a Playwright Locator: methods are coroutines, the object itself is not awaitable."""

    def __init__(self, page, key, visible=True):
        self.page, self.key, self.visible = page, key, visible

    async def click(self):
        self.page.calls.append(("click", self.key))

    async def check(self):
        self.page.calls.append(("check", self.key))

    async def fill(self, text):
        self.page.calls.append(("fill", self.key, text))

    async def press(self, key):
        self.page.calls.append(("press", self.key, key))

    async def is_visible(self):
        return self.visible


class FakePage:
    def __init__(self, hidden_labels=()):
        self.calls = []
        self.hidden_labels = set(hidden_labels)

    def get_by_role(self, role, name=None, exact=False):
        return FakeLocator(self, (role, name))

    def get_by_label(self, label, exact=False):
        return FakeLocator(self, ("label", label), visible=label not in self.hidden_labels)

    def locator(self, selector):
        return FakeLocator(self, ("css", selector))

    async def goto(self, url):
        self.calls.append(("goto", url))

    async def wait_for_load_state(self, *args, **kwargs):
        pass


class FakeExpect:
    async def to_be_visible(self):
        pass


@pytest.fixture
def no_browser_steps(monkeypatch):
    async def noop(*args, **kwargs):
        pass

    monkeypatch.setattr(web_scraping, "expect", lambda locator: FakeExpect())
    for step in ("change_language", "change_location", "choose_category"):
        monkeypatch.setattr(web_scraping, step, noop)


ARGS = SimpleNamespace(lang="en-US", country="United States", category="PC Laptops", ram=["16"],
                       screen_size=[], cpu=[], condition=[])


def test_apply_filter_clicks_the_tab_and_skips_values_without_a_label(no_browser_steps):
    page = FakePage(hidden_labels={"32 GB"})

    asyncio.run(web_scraping.apply_filter(page, "RAM Size", ["16", "32"], " GB"))

    assert ("click", ("tab", "RAM Size")) in page.calls
    checked = [call[1] for call in page.calls if call[0] == "check"]
    assert checked == [("label", "16 GB")]


def test_search_ebay_clicks_apply_and_types_the_query(no_browser_steps):
    page = FakePage()

    asyncio.run(web_scraping.search_ebay(page, "thinkpad x1", ARGS))

    assert ("click", ("label", "Apply")) in page.calls
    assert ("fill", ("css", web_scraping.CSS_SELECTOR_SEARCH_INPUT), "thinkpad x1") in page.calls
    assert ("press", ("css", web_scraping.CSS_SELECTOR_SEARCH_INPUT), "Enter") in page.calls


def test_search_ebay_types_the_query_before_the_filters(no_browser_steps):
    page = FakePage()

    asyncio.run(web_scraping.search_ebay(page, "thinkpad x1", ARGS))

    press = page.calls.index(("press", ("css", web_scraping.CSS_SELECTOR_SEARCH_INPUT), "Enter"))
    all_filters = page.calls.index(("click", ("label", "All Filters")))
    assert press < all_filters


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("$337.99", "$337.99"),
        ("$1,299.99", "$1,299.99"),
        ("$12,500", "$12,500"),
        ("$1,131.59 to $1,345.59", "$1,131.59, $1,345.59"),
        ("125 000 тенге", "125 000 тенге"),
        ("no price", "N/A"),
    ],
)
def test_extract_prices_keeps_thousands_separators(text, expected):
    assert asyncio.run(extract_prices([text], price_patterns)) == [expected]


# --- #13: strict-mode Error and AssertionError are handled like a timeout ---

class RaisingLocator(FakeLocator):
    def __init__(self, page, key, exc):
        super().__init__(page, key)
        self.exc = exc

    async def click(self):
        raise self.exc

    async def check(self):
        raise self.exc


class RaisingPage(FakePage):
    """Every get_by_* locator raises exc on click/check."""

    def __init__(self, exc):
        super().__init__()
        self.exc = exc

    def get_by_role(self, role, name=None, exact=False):
        return RaisingLocator(self, (role, name), self.exc)

    def get_by_label(self, label, exact=False):
        return RaisingLocator(self, ("label", label), self.exc)

    def get_by_text(self, text):
        return RaisingLocator(self, ("text", text), self.exc)

    def locator(self, selector):
        return RaisingLocator(self, ("css", selector), self.exc)

    async def evaluate(self, script):
        return "ru"


EXCEPTIONS = [PlaywrightError("strict mode violation"), AssertionError("not visible")]
EXC_IDS = ["playwright-error", "assertion-error"]
# Steps that only select what to scrape (not WHICH listings) warn and continue.
CONTINUE_STEPS = [
    lambda page: web_scraping.change_language(page, "en-US"),
    lambda page: web_scraping.apply_filter(page, "RAM Size", ["16"], " GB"),
]
# Steps that decide which listings are scraped stop the run on a non-timeout error.
STOP_STEPS = [
    lambda page: web_scraping.change_location(page, "United States"),
    lambda page: web_scraping.choose_category(page, "PC Laptops"),
]


class AlwaysRaises:
    def __init__(self, exc):
        self.exc = exc

    async def to_be_visible(self):
        raise self.exc


def run_logged(coro):
    messages = []
    sink = web_scraping.logger.add(messages.append, level="WARNING")
    try:
        asyncio.run(coro)
    finally:
        web_scraping.logger.remove(sink)
    return messages


@pytest.mark.parametrize("exc", EXCEPTIONS, ids=EXC_IDS)
@pytest.mark.parametrize("step", CONTINUE_STEPS, ids=["language", "filter"])
def test_language_and_filter_log_and_continue_on_error_or_assertion(monkeypatch, step, exc):
    monkeypatch.setattr(web_scraping, "expect", lambda locator: AlwaysRaises(exc))

    messages = run_logged(step(RaisingPage(exc)))

    assert any(str(exc) in str(m) for m in messages)


@pytest.mark.parametrize("exc", EXCEPTIONS, ids=EXC_IDS)
@pytest.mark.parametrize("step", STOP_STEPS, ids=["location", "category"])
def test_location_and_category_stop_the_run_on_error_or_assertion(monkeypatch, step, exc):
    monkeypatch.setattr(web_scraping, "expect", lambda locator: AlwaysRaises(exc))
    messages = []
    sink = web_scraping.logger.add(messages.append, level="ERROR")
    try:
        with pytest.raises(type(exc)):
            asyncio.run(step(RaisingPage(exc)))
    finally:
        web_scraping.logger.remove(sink)

    assert any("step" in str(m) for m in messages)


class TimeoutPage(RaisingPage):
    def __init__(self):
        super().__init__(PlaywrightTimeoutError("timeout"))


@pytest.mark.parametrize("step", STOP_STEPS, ids=["location", "category"])
def test_location_and_category_still_continue_on_timeout(monkeypatch, step):
    monkeypatch.setattr(web_scraping, "expect", lambda locator: FakeExpect())

    messages = run_logged(step(TimeoutPage()))

    assert any("Timeout" in str(m) for m in messages)


# Real AssertionError source: clicks succeed, expect(...).to_be_visible() fails.
def test_filter_continues_when_expect_fails_after_successful_click(monkeypatch):
    exc = AssertionError("not visible")
    monkeypatch.setattr(web_scraping, "expect", lambda locator: AlwaysRaises(exc))

    messages = run_logged(web_scraping.apply_filter(FakePage(), "RAM Size", ["16"], " GB"))

    assert any("not visible" in str(m) for m in messages)


def test_category_stops_when_expect_fails_after_successful_click(monkeypatch):
    monkeypatch.setattr(web_scraping, "expect", lambda locator: AlwaysRaises(AssertionError("not visible")))

    with pytest.raises(AssertionError):
        asyncio.run(web_scraping.choose_category(FakePage(), "PC Laptops"))


class LanguagePage(FakePage):
    """First language click times out, the fallback click raises a strict-mode Error."""

    def get_by_role(self, role, name=None, exact=False):
        loc = FakeLocator(self, (role, name))

        async def click():
            raise PlaywrightTimeoutError("timeout")

        loc.click = click
        return loc

    def locator(self, selector):
        loc = FakeLocator(self, ("css", selector))

        async def click():
            raise PlaywrightError("strict mode violation")

        loc.click = click
        return loc

    async def evaluate(self, script):
        return "ru"


def test_language_timeout_then_error_from_fallback_continues():
    messages = run_logged(web_scraping.change_language(LanguagePage(), "en-US"))

    assert any("strict mode violation" in str(m) for m in messages)
