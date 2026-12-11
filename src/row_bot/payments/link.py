"""Link (by Stripe), stage 1: the person's own official ``link-cli``, run from code, never as a model tool.

Link works in the US and Canada only. The person installs ``link-cli`` themselves (Row-Bot never installs it) and
signs in through Link's own page with a short phrase; ``link-cli`` keeps its own sign-in, which Row-Bot never
reads. A payment with Link is a spend request the person approves in their Link app (their only approval, D5),
then a one-time card that goes straight from ``link-cli``'s answer into the shop's card fields
(``browser.service.BrowserSession.fill_card``): it is never written, logged or shown to the model.

Every run: the path ``shutil.which`` found, an argument list (no shell), ``--format json``, a timeout. Its output
is read in memory and never logged. On Windows ``link-cli`` is a ``.cmd`` shim that ``cmd.exe`` reads, so every
argument is checked against a plain character set first (``_safe``): anything else is refused before running.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

from row_bot.payments.model import Payment

logger = logging.getLogger(__name__)

COMMAND = "link-cli"
INSTALL = "npm install -g @stripe/link-cli"
REGIONS = "Link works in the US and Canada only."
# Link runs in Link's test mode in the 5.5 preview: every spend request carries --test, and no setting, variable
# or model action changes that. Real money needs the card filler's QSA opinion (D7) and the safety suite (PAY6)
# first; going live is a code change with the owner's yes.
TEST_MODE = "Link runs in test mode in this preview: no real money moves."
CURRENCIES = frozenset({"USD", "CAD"})
# Statuses after which a spend request waits on nothing more.
APPROVED = "approved"
ENDED = frozenset({"denied", "expired", "canceled", "failed", "succeeded"})

# What cmd.exe reads as plain text inside an argument: no quotes, %, ^, &, |, <, >, ! or brackets.
_SAFE = re.compile(r"^[A-Za-z0-9 ._,:/'@+=$-]*$")


class LinkError(Exception):
    """``link-cli`` couldn't do it; the words are safe to show the person."""


@dataclass(frozen=True)
class Account:
    """Whether Link is ready on this computer: "missing" (no ``link-cli``), "signed_out" or "signed_in"."""

    state: str
    words: str


@dataclass(frozen=True)
class SignIn:
    """Link's own sign-in page and the short phrase the person checks there."""

    url: str
    phrase: str


@dataclass(frozen=True)
class Request:
    """A spend request at Link."""

    id: str
    status: str


class Card:
    """A one-time card from Link, held in memory only until it is filled and wiped. Never printed."""

    __slots__ = ("_fields",)

    def __init__(self, number: str, cvc: str, exp_month: int, exp_year: int, name: str = "",
                 postal_code: str = "") -> None:
        self._fields = {"number": number, "cvc": cvc, "exp_month": f"{exp_month:02d}",
                        "exp_year": str(exp_year), "name": name, "postal_code": postal_code}

    def fields(self) -> dict[str, str]:
        return dict(self._fields)

    def wipe(self) -> None:
        self._fields = {key: "" for key in self._fields}

    def __repr__(self) -> str:
        return "Card(…)"


Runner = Callable[[list[str], float], "subprocess.CompletedProcess[str]"]


def _run(argv: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, check=False, stdin=subprocess.DEVNULL)


def _safe(value: str) -> str:
    if not _SAFE.match(value):
        raise LinkError("Row-Bot couldn't pass these details to Link safely, so it didn't ask Link.")
    return value


class LinkCli:
    """The person's ``link-cli``, found on PATH."""

    def __init__(self, *, which: Callable[[str], str | None] | None = None, run: Runner | None = None) -> None:
        self._which = which or shutil.which
        self._run = run or _run

    def path(self) -> str:
        return self._which(COMMAND) or ""

    def _json(self, args: list[str], *, timeout: float = 30.0) -> dict:
        path = self.path()
        if not path:
            raise LinkError(f"Link isn't set up on this computer. {REGIONS}")
        argv = [path, *(_safe(str(arg)) for arg in args), "--format", "json"]
        try:
            done = self._run(argv, timeout)
        except subprocess.TimeoutExpired as exc:
            raise LinkError("Link didn't answer in time.") from exc
        except OSError as exc:
            raise LinkError("Row-Bot couldn't start link-cli.") from exc
        if done.returncode != 0:
            # Its output may hold account details: only the exit code is logged.
            logger.info("link-cli %s failed (exit %s)", args[0] if args else "", done.returncode)
            raise LinkError("Link said no to that request.")
        try:
            value = json.loads(done.stdout or "{}")
        except json.JSONDecodeError as exc:
            raise LinkError("Row-Bot couldn't read Link's answer.") from exc
        if isinstance(value, list) and len(value) == 1:
            value = value[0]  # link-cli 1.7 answers one object in a list (R25).
        if not isinstance(value, dict):
            raise LinkError("Row-Bot couldn't read Link's answer.")
        return value

    # ---- The person's sign-in (Settings › Payments) -----------------------------------------------

    def account(self) -> Account:
        if not self.path():
            return Account("missing", f"Install Stripe's Link tool first: {INSTALL}. {REGIONS} {TEST_MODE}")
        try:
            status = self._json(["auth", "status"])
        except LinkError:
            status = {}
        if status.get("authenticated") is True:
            return Account("signed_in", f"Connected to Link. {TEST_MODE}")
        return Account("signed_out", f"Sign in to Link to use it here. {REGIONS} {TEST_MODE}")

    def sign_in(self) -> SignIn:
        """Start Link's own sign-in: its page and the phrase to check there. The person finishes it there."""

        answer = self._json(["auth", "login", "--client-name", "Row-Bot"], timeout=60.0)
        url = str(answer.get("verification_url") or answer.get("verification_uri") or "")
        phrase = str(answer.get("phrase") or answer.get("user_code") or "")
        if not url.startswith("https://"):
            raise LinkError("Link didn't give a sign-in page.")
        return SignIn(url, phrase)

    def sign_out(self) -> None:
        self._json(["auth", "logout"])

    # ---- A payment ----------------------------------------------------------------------------------

    def request(self, payment: Payment) -> Request:
        """Ask Link for a one-time card for exactly this payment; the person approves it in their Link app."""

        total = payment.total
        if total.currency not in CURRENCIES:
            raise LinkError("Link pays in US or Canadian dollars only.")
        host = payment.payee.host
        context = (f"Row-Bot, the person's own assistant, is paying {host} {total.words()} for their order on "
                   f"{host}'s checkout page, at their request. They approve it here.")
        args = ["spend-request", "create", "--merchant-name", host, "--merchant-url", f"https://{host}",
                "--context", context, "--amount", str(total.minor), "--currency", total.currency.lower(),
                "--total", f"type:total,display_text:Total,amount:{total.minor}",
                "--credential-type", "card", "--request-approval", "--metadata", f"row_bot_payment:{payment.id}",
                # Always Link's test mode (TEST_MODE): its cards are test cards that charge nothing. A request's
                # mode is fixed when it's made, so checking, retrieving or cancelling it needs no flag.
                "--test"]
        for item in payment.items:
            name = re.sub(r"[^A-Za-z0-9 .'-]", " ", item.name).strip()[:80] or "Item"
            args += ["--line-item", f"name:{name},unit_amount:{item.price.minor},quantity:1"]
        answer = self._json(args)
        request_id = str(answer.get("id") or "")
        if not re.fullmatch(r"lsrq_[A-Za-z0-9]+", request_id):
            raise LinkError("Row-Bot couldn't read Link's answer.")
        return Request(request_id, str(answer.get("status") or ""))

    def check(self, request_id: str) -> Request:
        answer = self._json(["spend-request", "retrieve", request_id])
        return Request(request_id, str(answer.get("status") or ""))

    def card(self, request_id: str) -> Card:
        """The approved request's one-time card, in memory only."""

        answer = self._json(["spend-request", "retrieve", request_id, "--include", "card"])
        raw = answer.get("card")
        if not isinstance(raw, dict):
            raise LinkError("Link didn't give a card for this payment.")
        try:
            address = raw.get("billing_address") if isinstance(raw.get("billing_address"), dict) else {}
            return Card(str(raw["number"]), str(raw["cvc"]), int(raw["exp_month"]), int(raw["exp_year"]),
                        name=str(address.get("name") or ""), postal_code=str(address.get("postal_code") or ""))
        except (KeyError, TypeError, ValueError) as exc:
            raise LinkError("Link didn't give a card for this payment.") from exc
        finally:
            answer.clear()

    def cancel(self, request_id: str) -> None:
        self._json(["spend-request", "cancel", request_id])

