"""``payments.db``: every payment and what happened to it, and the person's allowances. Local only, never synced.

A payment's status changes only by compare-and-set (:func:`advance`), and every change is an event written before
the step it allows, so a crash leaves a status that says how far it got and nothing runs twice.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from row_bot.data_paths import get_row_bot_data_dir
from row_bot.payments import STORE_FILE
from row_bot.payments.model import Allowance, Item, Money, Payee, Payment

# Statuses that count against a limit: approved, under way, paid, or perhaps paid.
SPENDING = ("approved", "credential_requested", "submitting", "paid", "unsure")
IN_FLIGHT = ("credential_requested", "submitting")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY, payee_host TEXT NOT NULL, payee_name TEXT NOT NULL, currency TEXT NOT NULL,
    total_minor INTEGER NOT NULL, items TEXT NOT NULL, way TEXT NOT NULL, origin TEXT NOT NULL,
    allowance_id TEXT NOT NULL, from_content INTEGER NOT NULL, category TEXT NOT NULL, status TEXT NOT NULL,
    reason TEXT NOT NULL, reference TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
    chat_id TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, payment_id TEXT NOT NULL, at REAL NOT NULL, status TEXT NOT NULL,
    detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS allowances (
    id TEXT PRIMARY KEY, payee_host TEXT NOT NULL, currency TEXT NOT NULL, per_payment_minor INTEGER NOT NULL,
    per_month_minor INTEGER NOT NULL, ends_at REAL NOT NULL, paused INTEGER NOT NULL, created_at REAL NOT NULL);
"""

# Held while a payment is decided and approved, so two can't both fit in what's left of a limit.
lock = threading.RLock()
# Stores already given the columns added since the preview began (PAY2's chat_id).
_UPGRADED: set[Path] = set()


def _path() -> Path:
    return get_row_bot_data_dir() / STORE_FILE


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    """One writer at a time; each call its own transaction."""

    with lock:
        connection = sqlite3.connect(_path(), timeout=10)
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(_SCHEMA)
            _upgrade(connection)
            with connection:
                yield connection
        finally:
            connection.close()


def _upgrade(connection: sqlite3.Connection) -> None:
    path = _path()
    if path in _UPGRADED:
        return
    columns = {row[1] for row in connection.execute("PRAGMA table_info(payments)")}
    if "chat_id" not in columns:
        connection.execute("ALTER TABLE payments ADD COLUMN chat_id TEXT NOT NULL DEFAULT ''")
    _UPGRADED.add(path)


def _payment(row: sqlite3.Row | tuple) -> Payment:
    (pid, host, name, currency, total, items, way, origin, allowance_id, from_content, category, status, reason,
     reference) = row[:14]
    return Payment(payee=Payee(host, name), total=Money(total, currency), way=way, origin=origin,
                   items=tuple(Item(item[0], Money(item[1], item[2])) for item in json.loads(items)),
                   allowance_id=allowance_id, from_content=bool(from_content), category=category, id=pid,
                   status=status, reason=reason, reference=reference)


_COLUMNS = ("id, payee_host, payee_name, currency, total_minor, items, way, origin, allowance_id, from_content, "
            "category, status, reason, reference")


def quote(payment: Payment, *, now: float | None = None, chat_id: str = "") -> Payment:
    """Record a payment as quoted; one already recorded under its id comes back as it is (never quoted twice).
    *chat_id* is the conversation it was asked in ("" outside one). A turn that goes on after its card runs the tool
    again, which makes the payment anew: the same one still waiting in this chat comes back, so the person's answer
    finds exactly the payment its card asked about."""

    at = time.time() if now is None else now
    items = json.dumps([[item.name, item.price.minor, item.price.currency] for item in payment.items],
                       ensure_ascii=False)
    with _db() as db:
        found = db.execute(f"SELECT {_COLUMNS} FROM payments WHERE id = ?", (payment.id,)).fetchone()
        if found is not None:
            return _payment(found)
        waiting = db.execute(f"SELECT {_COLUMNS} FROM payments WHERE chat_id = ? AND chat_id != '' AND "
                             "status = 'quoted' AND reference = '' ORDER BY created_at DESC", (chat_id,)).fetchall()
        for earlier in map(_payment, waiting):
            if replace(earlier, id=payment.id) == payment:
                # Asked about now: what is paid counts towards this month's limits, not the month it first waited in.
                db.execute("UPDATE payments SET created_at = ?, updated_at = ? WHERE id = ?", (at, at, earlier.id))
                return earlier
        db.execute(f"INSERT INTO payments ({_COLUMNS}, created_at, updated_at, chat_id) VALUES "
                   "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'quoted', '', '', ?, ?, ?)",
                   (payment.id, payment.payee.host, payment.payee.name, payment.total.currency,
                    payment.total.minor, items, payment.way, payment.origin, payment.allowance_id,
                    int(payment.from_content), payment.category, at, at, str(chat_id or "")))
        db.execute("INSERT INTO events (payment_id, at, status, detail) VALUES (?, ?, 'quoted', '')",
                   (payment.id, at))
    return get(payment.id)  # type: ignore[return-value]


def in_chat(chat_id: str) -> list[Payment]:
    """The payments asked in conversation *chat_id*, oldest first."""

    if not chat_id:
        return []
    with _db() as db:
        rows = db.execute(f"SELECT {_COLUMNS} FROM payments WHERE chat_id = ? ORDER BY created_at",
                          (chat_id,)).fetchall()
    return [_payment(row) for row in rows]


def get(payment_id: str) -> Payment | None:
    with _db() as db:
        row = db.execute(f"SELECT {_COLUMNS} FROM payments WHERE id = ?", (payment_id,)).fetchone()
    return _payment(row) if row is not None else None


def advance(payment_id: str, expected: Iterable[str], to: str, *, reason: str = "", reference: str = "",
            allowance_id: str | None = None, now: float | None = None) -> bool:
    """Move a payment on only from one of the *expected* statuses: False when it wasn't in one (another step
    already moved it), and nothing changes."""

    at = time.time() if now is None else now
    expected = tuple(expected)
    marks = ", ".join("?" for _ in expected)
    with _db() as db:
        changed = db.execute(
            f"UPDATE payments SET status = ?, reason = ?, reference = CASE WHEN ? = '' THEN reference ELSE ? END, "
            f"allowance_id = COALESCE(?, allowance_id), updated_at = ? WHERE id = ? AND status IN ({marks})",
            (to, reason, reference, reference, allowance_id, at, payment_id, *expected)).rowcount
        if changed:
            db.execute("INSERT INTO events (payment_id, at, status, detail) VALUES (?, ?, ?, ?)",
                       (payment_id, at, to, reason))
    return bool(changed)


def with_status(statuses: Iterable[str]) -> list[Payment]:
    statuses = tuple(statuses)
    marks = ", ".join("?" for _ in statuses)
    with _db() as db:
        rows = db.execute(f"SELECT {_COLUMNS} FROM payments WHERE status IN ({marks}) ORDER BY created_at",
                          statuses).fetchall()
    return [_payment(row) for row in rows]


def recent(limit: int = 50) -> list[tuple[Payment, float]]:
    """The latest payments, newest first, each with when it was asked (Settings › Payments)."""

    with _db() as db:
        rows = db.execute(f"SELECT {_COLUMNS}, created_at FROM payments ORDER BY created_at DESC LIMIT ?",
                          (limit,)).fetchall()
    return [(_payment(row), float(row[14])) for row in rows]


def unsettled(payee_host: str, *, leaving_out: str = "") -> list[Payment]:
    """Payments to *payee_host* that were sent, or may have been, with no clear answer yet; oldest first."""

    with _db() as db:
        rows = db.execute(f"SELECT {_COLUMNS} FROM payments WHERE payee_host = ? AND id != ? "
                          "AND status IN ('submitting', 'unsure') ORDER BY created_at",
                          (payee_host, leaving_out)).fetchall()
    return [_payment(row) for row in rows]


def events(payment_id: str) -> list[tuple[str, str]]:
    """What happened to a payment, oldest first: (status, detail)."""

    with _db() as db:
        return db.execute("SELECT status, detail FROM events WHERE payment_id = ? ORDER BY seq",
                          (payment_id,)).fetchall()


def spent(currency: str, since: float, *, allowance_id: str = "", leaving_out: str = "",
          statuses: Iterable[str] = SPENDING) -> int:
    """Minor units approved or paid (or perhaps paid) since *since*, in one currency; for one allowance if given.
    *statuses* narrows it (``("unsure",)``: what may have gone through)."""

    counted = tuple(statuses)
    query = ("SELECT COALESCE(SUM(total_minor), 0) FROM payments WHERE currency = ? AND created_at >= ? AND id != ? "
             f"AND status IN ({', '.join('?' for _ in counted)})")
    values: list[object] = [currency, since, leaving_out, *counted]
    if allowance_id:
        query += " AND allowance_id = ?"
        values.append(allowance_id)
    with _db() as db:
        return int(db.execute(query, values).fetchone()[0])


def add_allowance(allowance: Allowance, *, now: float | None = None) -> Allowance:
    """Save an allowance the person made (Settings › Payments or its sheet; never a tool)."""

    at = time.time() if now is None else now
    with _db() as db:
        db.execute("INSERT INTO allowances (id, payee_host, currency, per_payment_minor, per_month_minor, ends_at, "
                   "paused, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (allowance.id, allowance.payee_host, allowance.per_payment.currency, allowance.per_payment.minor,
                    allowance.per_month.minor, allowance.ends_at, int(allowance.paused), at))
    return allowance


def allowances() -> list[Allowance]:
    with _db() as db:
        rows = db.execute("SELECT id, payee_host, currency, per_payment_minor, per_month_minor, ends_at, paused, "
                          "created_at FROM allowances ORDER BY created_at").fetchall()
    return [Allowance(payee_host=host, per_payment=Money(each, currency), per_month=Money(month, currency),
                      ends_at=ends_at, id=aid, paused=bool(paused), created_at=created)
            for aid, host, currency, each, month, ends_at, paused, created in rows]


def pause_allowance(allowance_id: str, paused: bool) -> bool:
    """Pause or resume one allowance; whether it exists."""

    with _db() as db:
        return db.execute("UPDATE allowances SET paused = ? WHERE id = ?", (int(paused), allowance_id)).rowcount > 0


def remove_allowance(allowance_id: str) -> None:
    with _db() as db:
        db.execute("DELETE FROM allowances WHERE id = ?", (allowance_id,))
