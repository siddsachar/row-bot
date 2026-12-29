"""The name on a commit a ``row-bot run`` is told to make where Git has none.

In the app Row-Bot asks which name the person's commits should have. Nobody is there to ask in a run, so a run told
to commit its work lost it: Git refused, and the changes stayed uncommitted. The result of the refused command now
says how to make that one commit in Row-Bot's name, with an address that can't belong to anyone (``.invalid`` is
reserved, RFC 2606). Only Git's own refusal starts it, so a name Git already has always stays; only under Hands-off,
and only when the person's own task asks for a commit. The name is given to that one command (``git -c``): no Git
setting changes, and the run records it (``commit_identity`` in ``summary.json``).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import re

NAME = "Row-Bot"
EMAIL = "row-bot@run.invalid"
COMMIT_NOTE = (
    "[Row-Bot: Git has no {missing} for commits here. The task asks for a commit and nobody is here to give one, so "
    "make this commit in Row-Bot's name: put `{options}` right after `git` in the commit command. Don't change Git's "
    "settings, and say in your answer that the commit carries a stand-in name or address.]"
)
_NAME_OPTION = f"-c user.name={NAME}"
_EMAIL_OPTION = f"-c user.email={EMAIL}"

# A task's sentences and clauses: "Don't commit the logs, but commit the rest" asks for one.
_CLAUSE = re.compile(r"[.!?;:,]+(?:\s|$)|\n|\bbut\b", re.I)
# Not a request: "the commit message", "commit 3f2a91c".
_NOT_ONE = r"(?!-|['’]s|\s+(?:messages?|history|hash(?:es)?|ids?|logs?|hooks?|[0-9a-f]{7,40})\b)"
_ASKS = re.compile(
    # "Commit.", "and commit", "remember to commit"
    r"(?:^\W*|\b(?:and|or|then|to|please|also|must|should|shall|will|you|can|always|finally|now|just)\s+)"
    rf"commit\b{_NOT_ONE}"
    # "when done commit your work"
    r"|\bcommit\s+(?:your|my|our|the|all|these|those|them|it|everything|any|only|each|every)\b"
    rf"|\b(?:run|use|with|via)\s+\W?git commit\b{_NOT_ONE}"
    # "make a commit", "create one signed commit"
    rf"|\b(?:make|create|add|write|leave|produce|record)\s+(?:\w+\s+){{0,3}}commits?\b{_NOT_ONE}"
    # "leave it committed", "everything must be committed"
    r"|\b(?:be|is|are|get|have|leave|keep)\s+(?:\w+\s+){0,3}committed\b",
    re.I)
# Right before the request: "don't push or commit", "without making a commit", "no new commit"; not "don't forget to".
_NEGATED = re.compile(r"(?:\b(?:not|never|nothing|without|avoid|instead of|rather than|nor)|n['’]t)\s+"
                      r"(?!(?:forget|fail|hesitate)\b)(?:\w+\s+){0,3}$|\bno\s+(?:\w+\s+)?$", re.I)

# Where the run in progress records the stand-in its commits carry; None when it may use none.
_record: dict[str, str] | None = None


def asks_for_a_commit(task: str) -> bool:
    """Whether the person's *task* tells Row-Bot to commit (not one that forbids it, or only mentions a commit)."""
    return any(not _NEGATED.search(clause[:asked.start()] + asked.group()[:_verb_at(asked)])
               for clause in _CLAUSE.split(str(task or "")) for asked in _ASKS.finditer(clause))


def _verb_at(asked: re.Match[str]) -> int:
    """Where the request's own words begin: "and", "to" and "you" before "commit" belong to what leads to it."""
    return max(asked.group().lower().rfind("commit"), 0) if asked.group().lower().endswith("commit") else 0


@contextmanager
def for_the_task(task: str, approval_mode: str, record: dict[str, str]) -> Iterator[None]:
    """While a run drives *task*, it may commit in Row-Bot's name where the module's rules allow it; *record* gets
    the name and address once a commit carries them."""
    global _record
    earlier, _record = _record, record if approval_mode == "full" and asks_for_a_commit(task) else None
    try:
        yield
    finally:
        _record = earlier


def after_command(command: str, output: str, exit_code: int | None, folder: str) -> str:
    """The note for a command whose commit Git refused for want of a name, else "". A commit made with the stand-in
    goes into the run's record."""
    if _record is None:
        return ""
    from row_bot.developer.git import has_no_identity

    if has_no_identity(output) and re.search(r"\bgit\b", command):
        return _note(folder)
    if EMAIL in command and exit_code == 0:
        _record.update(name=NAME, email=EMAIL)
    return ""


def _note(folder: str) -> str:
    from row_bot.developer.git import identity_in

    name, email = identity_in(folder)
    if name and email:  # Another folder's repository: its own refusal says what it needs.
        name = email = ""
    missing = " or ".join(word for word, given in (("name", name), ("email", email)) if not given)
    options = " ".join(option for option, given in ((_NAME_OPTION, name), (_EMAIL_OPTION, email)) if not given)
    return COMMIT_NOTE.format(missing=missing, options=options)


__all__ = ["COMMIT_NOTE", "EMAIL", "NAME", "after_command", "asks_for_a_commit", "for_the_task"]
