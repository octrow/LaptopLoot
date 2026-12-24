"""Tests for the orchestration and browser helpers in main.py."""

import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault("SERVICE_ACCOUNT_FILE", "dummy.json")  # import-time check only; no Sheets call is made

import main as main_mod


class _FakePW:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeBrowser:
    def __init__(self):
        self.context_kwargs = None
        self.page = object()
        self.closed = False

    async def new_context(self, **kwargs):
        self.context_kwargs = kwargs
        return object()

    async def new_page(self):
        return self.page

    async def close(self):
        self.closed = True


class _FakeChromium:
    def __init__(self):
        self.launch_kwargs = None
        self.result = object()

    async def launch(self, **kwargs):
        self.launch_kwargs = kwargs
        return self.result


def _args(**overrides):
    return SimpleNamespace(**{
        "new_table": False,
        "lang": "de-DE",
        "timezone": "Europe/Berlin",
        "location": {"longitude": 1.0, "latitude": 2.0},
        **overrides,
    })


def _patch_world(monkeypatch, settings):
    browser = _FakeBrowser()
    scraped = []
    saved = []

    async def fake_setup_browser(p):
        return browser

    async def fake_scrape(page, query, args, on_row):
        scraped.append((page, query, args))
        return [{"title": "x"}]

    async def fake_save(sheet_id, name, data):
        saved.append((sheet_id, name, data))

    monkeypatch.setattr(main_mod, "async_playwright", lambda: _FakePW())
    monkeypatch.setattr(main_mod, "setup_browser", fake_setup_browser)
    monkeypatch.setattr(main_mod, "scrape_ebay_listings", fake_scrape)
    monkeypatch.setattr(main_mod, "save_to_google_sheet", fake_save)
    monkeypatch.setattr(main_mod, "settings", settings)
    return browser, scraped, saved


def test_setup_browser_passes_flag_as_headless():
    chromium = _FakeChromium()
    p = SimpleNamespace(chromium=chromium)

    result = asyncio.run(main_mod.setup_browser(p))
    assert result is chromium.result
    assert chromium.launch_kwargs == {"headless": False}

    asyncio.run(main_mod.setup_browser(p, without_browser=True))
    assert chromium.launch_kwargs == {"headless": True}


def test_setup_page_returns_new_page():
    browser = _FakeBrowser()

    assert asyncio.run(main_mod.setup_page(browser)) is browser.page


def test_main_scrapes_and_saves_to_configured_sheet(monkeypatch):
    browser, scraped, saved = _patch_world(
        monkeypatch, {"SPREADSHEET_ID": "sid", "SHEET_NAME": "Sheet"}
    )
    monkeypatch.setenv("SEARCH_QUERY", "thinkpad")
    args = _args()

    assert asyncio.run(main_mod.main(args)) == 0

    assert scraped == [(browser.page, "thinkpad", args)]
    assert saved == [("sid", "Sheet", [{"title": "x"}])]
    assert browser.closed
    assert browser.context_kwargs == {
        "locale": "de-DE",
        "timezone_id": "Europe/Berlin",
        "geolocation": {"longitude": 1.0, "latitude": 2.0},
        "permissions": ["geolocation"],
    }


def test_main_new_table_saves_without_spreadsheet_id(monkeypatch):
    _, _, saved = _patch_world(
        monkeypatch, {"SPREADSHEET_ID": "sid", "SHEET_NAME": "Sheet"}
    )
    monkeypatch.setenv("SEARCH_QUERY", "thinkpad")

    assert asyncio.run(main_mod.main(_args(new_table=True))) == 0

    assert saved == [(None, "Sheet", [{"title": "x"}])]


def test_main_prompts_for_query_and_uses_default_sheet_name(monkeypatch):
    _, scraped, saved = _patch_world(monkeypatch, {})
    for name in ("SEARCH_QUERY", "SPREADSHEET_ID", "SHEET_NAME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt="": "dell")

    assert asyncio.run(main_mod.main(_args())) == 0

    assert scraped[0][1] == "dell"
    assert saved == [(None, "eBay Laptops", [{"title": "x"}])]
