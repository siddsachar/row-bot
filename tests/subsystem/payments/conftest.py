"""Payments with a scratch data folder, the preview build and the person's switch on (a £200 monthly limit)."""

from __future__ import annotations

from decimal import Decimal

import pytest

import row_bot.payments as payments
from tests.fixtures.payments import FakeProvider


@pytest.fixture
def data(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(folder))
    monkeypatch.setenv(payments.PREVIEW_ENV, "1")
    return folder


@pytest.fixture
def on(data):
    payments.save_settings(payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="GBP"))
    return data


@pytest.fixture
def shop():
    return FakeProvider()
