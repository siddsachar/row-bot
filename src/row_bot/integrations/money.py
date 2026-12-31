"""Words that mean money, and a listing's own words that it handles a person's mail, files or passwords.

A chat never offers a community server for either (``scope``): a wrong one could do real harm there. Read over the
person's message, what the model asked for and the server's own words, so it errs on the side of offering none."""
from __future__ import annotations

import re

_WORDS = frozenset("""
    bank banks banking banker bankers iban ibans overdraft overdrafts
    balance balances money cash cashflow payee payees remittance remittances
    payment payments payout payouts paycheck paychecks paycheque paycheques payslip payslips payroll payrolls
    salary salaries wage wages
    loan loans lender lenders lending mortgage mortgages
    broker brokers brokerage brokerages trading trader traders forex stocks etf etfs
    invest investing investment investments investor investors pension pensions 401k
    wallet wallets crypto cryptos cryptocurrency cryptocurrencies bitcoin btc ethereum stablecoin stablecoins usdc usdt defi
    invoice invoices invoicing billing expense expenses reimbursement reimbursements
    tax taxes taxation vat accounting accountant accountants bookkeeping
    finance finances financial fintech
""".split())
_PHRASES = re.compile(
    r"\b(?:credit[ -]+(?:cards?|scores?|limits?|reports?|unions?)|debit[ -]+cards?|direct[ -]+debits?|(?:sort|swift)[ -]+codes?"
    r"|routing[ -]+numbers?|(?:wire|sepa|ach)[ -]+transfers?|savings?[ -]+accounts?|(?:checking|current)[ -]+accounts?"
    r"|stock[ -]+(?:markets?|prices?|trades?|portfolios?|quotes?|exchanges?)"
    r"|pay(?:ing)?[ -]+(?:my|our|the|your|a)[ -]+(?:\w+[ -]+)?(?:bills?|rent|fees?|fines?)"
    r"|(?:my|our|your)[ -]+(?:\w+[ -]+)?bills|spending|(?:my|our|your|consumer|student|card)[ -]+debts?)\b", re.IGNORECASE)
# Those of the words above that aren't about money here: "a message broker", "a work-life balance", "a food bank".
_NOT_MONEY = re.compile(
    r"\b(?:(?:message|event|mqtt|emqx|kafka|amqp|data|context|agent|task|tool|token|request)[ -]+brokers?"
    r"|brokers?[ -]+(?:messages|topics|queues)|world[ -]+bank|bank[ -]+holidays?|(?:context|token)[ -]+tax|no payment|(?:load|work[ -]life|colou?r|white|energy|sound|hormon\w+)[ -]+balances?"
    r"|balances?[ -]+(?:between|of power)|trading[ -]+cards?(?:[ -]+games?)?|(?:memory|sperm|blood|food|power|river|snow|data)[ -]+banks?)\b", re.IGNORECASE)

_HANDLES = r"(?:read(?:s|ing|er)?\b|(?:send|search|access|manage|delet|forward|fetch|open|writ|edit|stor|sync|scan|index|upload|organi[sz]|retriev|triag)\w*)"
_NEAR = r"(?:[\s,/&]+[\w'’-]+){0,4}?[\s,/&]+"
_THEIRS = r"(?:my|your|the user['’]?s|users?['’]|local|personal|private)"
_PRIVATE = re.compile(
    rf"\b{_HANDLES}{_NEAR}(?:e-?mails?|gmail|inbox(?:es)?|mailbox(?:es)?|passwords?)\b"
    rf"|\b{_HANDLES}{_NEAR}{_THEIRS}[ -]+(?:\w+[ -]+)?(?:files?|folders?|documents|mail)\b"
    rf"|\b{_HANDLES}{_NEAR}files? on your\b", re.IGNORECASE)


def _apart(text: str) -> str:
    """A name written in one piece ("BankBalanceMcp", "bank_balance") as words."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).replace("_", " ")


def about(*texts: str) -> bool:
    """Whether any of the texts speaks of money."""
    for text in texts:
        for said in {text, _apart(text)}:
            said = _NOT_MONEY.sub(" ", said)
            if _WORDS & set(re.findall(r"[^\W_]+", said.casefold())) or _PHRASES.search(said):
                return True
    return False


_AN_ACCOUNT = frozenset("bank banks banking iban ibans brokerage brokerages wallet wallets overdraft pension".split())


def an_account(text: str) -> bool:
    """Whether a request is about what someone holds at a bank, a broker or in a wallet, whoever keeps it."""
    said = _NOT_MONEY.sub(" ", text)
    return bool(_AN_ACCOUNT & set(re.findall(r"[^\W_]+", said.casefold()))) or bool(
        re.search(r"\b(?:savings?|checking|current)[ -]+accounts?\b", said, re.IGNORECASE))


def reads_private(description: str) -> bool:
    """Whether a listing says it reads or sends a person's mail, files or passwords."""
    return bool(_PRIVATE.search(description))
