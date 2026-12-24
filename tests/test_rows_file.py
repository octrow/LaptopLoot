"""Scraped rows are appended to a local file as they come, so a failed run keeps them."""

import asyncio
import json
import os
from types import SimpleNamespace

import pytest
from loguru import logger

os.environ.setdefault("SERVICE_ACCOUNT_FILE", "dummy.json")  # import-time check only; no Sheets call is made

import main as main_mod  # noqa: E402
from modules import web_scraping  # noqa: E402


class _FakePW:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeBrowser:
    async def new_context(self, **kwargs):
        return object()

    async def new_page(self):
        return _FakePage()

    async def close(self):
        pass


class _FakePage:
    """Two result pages with two listings each; a listing is its name."""

    number = 1

    def locator(self, selector):
        async def all_listings():
            return [f"p{self.number}-a", f"p{self.number}-b"]

        return SimpleNamespace(all=all_listings)


@pytest.fixture
def world(monkeypatch, tmp_path):
    """Real main and scraping loop; browser, eBay and Sheets are fakes."""
    state = SimpleNamespace(uploaded=[], logs=[], crash_on=None, error=RuntimeError("blocked"),
                            save_error=None, dir=tmp_path / "laptoploot")

    async def fake_browser(p):
        return _FakeBrowser()

    async def fake_search(page, query, args):
        pass

    async def fake_extract(listing, selector, name):
        if listing == state.crash_on:
            raise state.error
        return listing

    async def fake_next(page):
        page.number += 1
        return page.number <= 2

    async def fake_save(sheet_id, name, data):
        if state.save_error:
            raise state.save_error
        state.uploaded.extend(data)

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("SEARCH_QUERY", "thinkpad")
    monkeypatch.setattr(main_mod, "async_playwright", lambda: _FakePW())
    monkeypatch.setattr(main_mod, "setup_browser", fake_browser)
    monkeypatch.setattr(main_mod, "save_to_google_sheet", fake_save)
    monkeypatch.setattr(web_scraping, "search_ebay", fake_search)
    monkeypatch.setattr(web_scraping, "extract_element", fake_extract)
    monkeypatch.setattr(web_scraping, "navigate_to_next_page", fake_next)
    sink = logger.add(state.logs.append, level="ERROR", format="{message}")
    yield state
    logger.remove(sink)


def _run():
    args = SimpleNamespace(new_table=False, lang="en-EN", timezone="US/Eastern", location={}, pages=None)
    return asyncio.run(main_mod.main(args))


def _saved_names(state):
    (path,) = state.dir.glob("*.jsonl")
    assert any(str(path) in line for line in state.logs), "the log does not name the rows file"
    return [json.loads(line)["Name"] for line in path.read_text(encoding="utf-8").splitlines()]


def test_crash_on_page_2_keeps_earlier_rows(world):
    world.crash_on = "p2-b"

    assert _run() == 1
    assert _saved_names(world) == ["p1-a", "p1-b", "p2-a"]
    assert world.uploaded == []


def test_interrupt_keeps_earlier_rows(world):
    world.crash_on, world.error = "p2-a", asyncio.CancelledError()  # what Ctrl+C raises inside asyncio.run

    with pytest.raises(asyncio.CancelledError):
        _run()
    assert _saved_names(world) == ["p1-a", "p1-b"]


def test_sheets_error_keeps_all_rows(world):
    world.save_error = RuntimeError("quota")

    assert _run() == 1
    assert _saved_names(world) == ["p1-a", "p1-b", "p2-a", "p2-b"]


def test_normal_runs_upload_all_rows_and_use_one_file_each(world):
    assert _run() == 0
    assert _run() == 0

    assert [row["Name"] for row in world.uploaded] == ["p1-a", "p1-b", "p2-a", "p2-b"] * 2
    assert len(list(world.dir.glob("*.jsonl"))) == 2
    assert world.logs == []
