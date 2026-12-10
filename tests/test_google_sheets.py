"""Tests for modules.google_sheets."""

import asyncio
import json
import os
from types import SimpleNamespace

os.environ.setdefault("SERVICE_ACCOUNT_FILE", "dummy.json")  # import-time check only; no Sheets call is made

import gspread

from modules import google_sheets


class _FakeWorksheet:
    id = 7

    def __init__(self, rows=1, cols=1):
        self.rows = rows
        self.cols = cols
        self.added_rows = []
        self.added_cols = []
        self.appended = []

    async def get_all_values(self):
        return [["x"]] * self.rows

    async def row_values(self, n):
        return ["x"] * self.cols

    async def add_rows(self, n):
        self.added_rows.append(n)

    async def add_cols(self, n):
        self.added_cols.append(n)

    async def append_rows(self, values, value_input_option=None):
        self.appended.append((values, value_input_option))


class _FakeSpreadsheet:
    title = "T"

    def __init__(self, sid, worksheet, missing=False):
        self.id = sid
        self.ws = worksheet
        self.missing = missing
        self.added = []

    async def worksheet(self, name):
        if self.missing:
            raise gspread.exceptions.WorksheetNotFound(name)
        return self.ws

    async def add_worksheet(self, title, rows, cols):
        self.added.append((title, rows, cols))
        return self.ws


class _FakeClient:
    def __init__(self, spreadsheet):
        self.spreadsheet = spreadsheet
        self.created = []
        self.opened = []
        self.permissions = []

    async def create(self, title):
        self.created.append(title)
        return self.spreadsheet

    async def open_by_key(self, key):
        self.opened.append(key)
        return self.spreadsheet

    async def insert_permission(self, *args, **kwargs):
        self.permissions.append((args, kwargs))


def _install_client(monkeypatch, client):
    class Manager:
        def __init__(self, *a, **k):
            pass

        async def authorize(self):
            return client

    monkeypatch.setattr(google_sheets.gspread_asyncio, "AsyncioGspreadClientManager", Manager)


def test_load_settings_creates_missing_file(monkeypatch, tmp_path):
    path = tmp_path / "s.json"
    monkeypatch.setattr(google_sheets, "SETTINGS_FILE", str(path))
    assert google_sheets.load_settings() == {}
    assert json.loads(path.read_text()) == {}


def test_save_then_load_settings_roundtrip(monkeypatch, tmp_path):
    monkeypatch.setattr(google_sheets, "SETTINGS_FILE", str(tmp_path / "s.json"))
    google_sheets.save_settings({"SPREADSHEET_ID": "abc", "n": 2})
    assert google_sheets.load_settings() == {"SPREADSHEET_ID": "abc", "n": 2}


def test_get_creds_loads_service_account_with_scopes(monkeypatch):
    calls = {}
    sentinel = object()

    class FakeCreds:
        def with_scopes(self, scopes):
            calls["scopes"] = scopes
            return sentinel

    def from_file(path):
        calls["path"] = path
        return FakeCreds()

    monkeypatch.setattr(
        google_sheets, "Credentials", SimpleNamespace(from_service_account_file=from_file)
    )
    assert google_sheets.get_creds() is sentinel
    assert calls["path"] == google_sheets.SERVICE_ACCOUNT_FILE
    assert len(calls["scopes"]) == 3
    assert "https://www.googleapis.com/auth/spreadsheets" in calls["scopes"]


def test_resize_worksheet_adds_missing_rows_and_cols():
    ws = _FakeWorksheet(rows=2, cols=1)
    asyncio.run(google_sheets.resize_worksheet(ws, 5, 3))
    assert ws.added_rows == [3]
    assert ws.added_cols == [2]


def test_resize_worksheet_noop_when_large_enough():
    ws = _FakeWorksheet(rows=10, cols=10)
    asyncio.run(google_sheets.resize_worksheet(ws, 5, 3))
    assert ws.added_rows == []
    assert ws.added_cols == []


def test_resize_worksheet_swallows_errors():
    class Broken(_FakeWorksheet):
        async def get_all_values(self):
            raise RuntimeError("api down")

    ws = Broken()
    asyncio.run(google_sheets.resize_worksheet(ws, 5, 3))
    assert ws.added_rows == []


def test_save_existing_spreadsheet_appends_flattened_rows(monkeypatch):
    ws = _FakeWorksheet(rows=5, cols=5)
    sheet = _FakeSpreadsheet("sid", ws)
    client = _FakeClient(sheet)
    _install_client(monkeypatch, client)

    asyncio.run(google_sheets.save_to_google_sheet("sid", "s", [{"a": 1, "b": ["x", 2]}]))

    assert client.opened == ["sid"]
    assert client.created == []
    assert ws.appended == [([[1, "x, 2"]], "RAW")]


def test_save_creates_worksheet_when_missing(monkeypatch):
    ws = _FakeWorksheet(rows=5, cols=5)
    sheet = _FakeSpreadsheet("sid", ws, missing=True)
    _install_client(monkeypatch, _FakeClient(sheet))

    asyncio.run(google_sheets.save_to_google_sheet("sid", "s", [{"a": 1}, {"a": 2}]))

    assert sheet.added == [("s", 100, 20)]
    assert ws.appended == [([[1], [2]], "RAW")]


def test_save_without_id_creates_spreadsheet_and_persists_id(monkeypatch, tmp_path):
    path = tmp_path / "s.json"
    monkeypatch.setattr(google_sheets, "SETTINGS_FILE", str(path))
    monkeypatch.setattr(google_sheets, "settings", {})
    ws = _FakeWorksheet(rows=5, cols=5)
    sheet = _FakeSpreadsheet("new", ws)
    client = _FakeClient(sheet)
    _install_client(monkeypatch, client)

    asyncio.run(google_sheets.save_to_google_sheet(None, "s", [{"a": 1}]))

    assert client.created == ["Laptop Loot Data"]
    assert client.opened == []
    assert client.permissions == [(("new", None), {"perm_type": "anyone", "role": "writer"})]
    assert json.loads(path.read_text()) == {"SPREADSHEET_ID": "new"}
    assert ws.appended == [([[1]], "RAW")]
