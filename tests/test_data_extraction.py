"""Tests for modules.data_extraction."""

import asyncio

import pytest

from modules import data_extraction
from modules.data_extraction import (
    extract_element,
    extract_shipping_info,
    get_visible_texts,
    handle_shipping_cost,
    handle_special_cases,
    shipping_patterns,
)


class FakeElement:
    """Like a Playwright element handle: methods are coroutines."""

    def __init__(self, text, visible=True, href=None):
        self.text, self.visible, self.href = text, visible, href

    async def is_visible(self):
        return self.visible

    async def text_content(self):
        return self.text

    async def get_attribute(self, name):
        return self.href if name == "href" else None


class FakeLocator:
    def __init__(self, elements, raise_on_all):
        self.elements, self.raise_on_all = elements, raise_on_all

    async def all(self):
        if self.raise_on_all:
            raise RuntimeError("locator failed")
        return self.elements


class FakeListing:
    def __init__(self, elements=(), html="", raise_on_all=False):
        self.elements, self.html, self.raise_on_all = list(elements), html, raise_on_all

    def locator(self, selector):
        return FakeLocator(self.elements, self.raise_on_all)

    async def content(self):
        return self.html


class FakeNlp:
    """Canned replacement for NaturalLanguageProcessor."""

    def __init__(self, found):
        self.found = found

    def clean_html(self, html):
        return "soup"

    def extract_relevant_text(self, soup, element_name):
        return "text"

    def process_text(self, text):
        return ["tokens"]

    def find_element(self, element_name, tokens):
        return self.found

    def get_element_code(self, soup, element):
        return "<b>x</b>"


def test_get_visible_texts_skips_hidden_elements_and_keeps_order():
    elements = [FakeElement("a"), FakeElement("hidden", visible=False), FakeElement("b")]

    assert asyncio.run(get_visible_texts(elements)) == ["a", "b"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Free shipping", "Free"),
        ("Free local pickup", "Local"),
        ("+$20.00 shipping", "20.00"),
        ("nothing", "No shipping info"),
    ],
)
def test_extract_shipping_info_classifies_each_text(text, expected):
    assert asyncio.run(extract_shipping_info([text], shipping_patterns)) == [expected]


@pytest.mark.parametrize("text", ["Free delivery", "Бесплатная доставка"])
def test_handle_shipping_cost_free_text_is_zero(text):
    assert asyncio.run(handle_shipping_cost([text])) == 0.0


def test_handle_shipping_cost_extracts_the_number():
    assert asyncio.run(handle_shipping_cost(["$5.99 shipping"])) == ["5.99"]


def test_handle_shipping_cost_without_texts_is_not_available():
    assert asyncio.run(handle_shipping_cost([])) == "N/A"


def test_handle_shipping_cost_skips_texts_without_digits():
    assert asyncio.run(handle_shipping_cost(["abc"])) == []


def test_handle_special_cases_url_returns_first_href():
    elements = [FakeElement("a", href="/itm/1"), FakeElement("b", href="/itm/2")]

    assert asyncio.run(handle_special_cases("url", elements, ["a", "b"])) == "/itm/1"


def test_handle_special_cases_price_extracts_prices():
    assert asyncio.run(handle_special_cases("price", [], ["$337.99"])) == ["$337.99"]


def test_handle_special_cases_shipping_cost_uses_shipping_info():
    assert asyncio.run(handle_special_cases("shipping cost", [], ["Free shipping"])) == ["Free"]


@pytest.mark.parametrize("name", ["time left", "title"])
def test_handle_special_cases_other_names_return_stripped_texts(name):
    assert asyncio.run(handle_special_cases(name, [], ["  3d 2h  ", "x\n"])) == ["3d 2h", "x"]


def test_extract_element_without_elements_is_not_available():
    assert asyncio.run(extract_element(FakeListing(), ".title", "title")) == "N/A"


def test_extract_element_returns_stripped_visible_texts():
    listing = FakeListing([FakeElement(" Laptop "), FakeElement("hidden", visible=False)])

    assert asyncio.run(extract_element(listing, ".title", "title")) == ["Laptop"]


def test_extract_element_falls_back_to_nlp_when_locator_fails(monkeypatch):
    calls = []

    async def fake_nlp(listing, element_name):
        calls.append((listing, element_name))
        return "fallback"

    monkeypatch.setattr(data_extraction, "extract_data_nlp", fake_nlp)
    listing = FakeListing(raise_on_all=True)

    assert asyncio.run(extract_element(listing, ".title", "title")) == "fallback"
    assert calls == [(listing, "title")]


def test_extract_data_nlp_returns_element_code_when_found(monkeypatch):
    monkeypatch.setattr(data_extraction, "nlp", FakeNlp(found="el"))

    assert asyncio.run(data_extraction.extract_data_nlp(FakeListing(html="<p/>"), "title")) == "<b>x</b>"


def test_extract_data_nlp_is_not_available_when_nothing_found(monkeypatch):
    monkeypatch.setattr(data_extraction, "nlp", FakeNlp(found=None))

    assert asyncio.run(data_extraction.extract_data_nlp(FakeListing(html="<p/>"), "title")) == "N/A"


class BadTypesNlp(FakeNlp):
    """Like the real NLP stack: str where a soup is expected, list where a doc is expected."""

    def extract_relevant_text(self, soup, element_name):
        return soup.get_text()  # soup is a str -> AttributeError

    def find_element(self, element_name, tokens):
        return tokens.ents  # tokens is a list -> AttributeError


class NoneCodeNlp(FakeNlp):
    def get_element_code(self, soup, element):
        return None


class ListCodeNlp(FakeNlp):
    def get_element_code(self, soup, element):
        return ["<b>x</b>"]


class KeyErrorNlp(FakeNlp):
    def find_element(self, element_name, tokens):
        return {}["missing"]


@pytest.mark.parametrize("nlp_cls", [BadTypesNlp, NoneCodeNlp, ListCodeNlp, KeyErrorNlp])
def test_extract_data_nlp_wrong_types_give_na_and_log_warning(monkeypatch, nlp_cls):
    monkeypatch.setattr(data_extraction, "nlp", nlp_cls(found="el"))
    messages = []
    sink = data_extraction.logger.add(messages.append, level="WARNING")
    try:
        result = asyncio.run(data_extraction.extract_data_nlp(FakeListing(html="<p/>"), "title"))
    finally:
        data_extraction.logger.remove(sink)

    assert result == "N/A"
    assert any("title" in str(m) for m in messages)


def test_extract_data_nlp_listing_without_content_gives_na(monkeypatch):
    monkeypatch.setattr(data_extraction, "nlp", FakeNlp(found="el"))

    class Locator:  # a Playwright Locator has no content()
        pass

    assert asyncio.run(data_extraction.extract_data_nlp(Locator(), "title")) == "N/A"
