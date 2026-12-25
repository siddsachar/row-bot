"""Remove finishes by itself when a virus scanner or the search indexer holds a file for a moment on Windows (5.6)."""
# ruff: noqa: F811 -- the shared library fixture.
import os
from pathlib import Path
import sys
import threading
import traceback

import pytest

from row_bot import file_replace
from tests.subsystem.knowledge_graph.test_document_removal import document, stack  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]
#: What Windows refuses while a file is open elsewhere. It lets one be linked, so ``os.link`` isn't here.
REFUSED = ("rename", "replace", "unlink", "rmdir")


def held(path) -> PermissionError:
    error = PermissionError(13, "held", str(path))
    error.winerror = 5 if os.path.isdir(path) else 32
    return error


def by_row_bot() -> str:
    """The function of Row-Bot's own that asked for this, or nothing for SQLite, the tests and the like."""
    return next((frame.name for frame in reversed(traceback.extract_stack())
                 if "row_bot" in Path(frame.filename).parts and Path(frame.filename).name != "file_replace.py"), "")


def remove(stack, everything, monkeypatch, refuse=lambda step, tries: False):
    """Remove a new document; the result and every step it took. *refuse* says which are held, by step and try."""
    docs, steps, tries = stack["docs"], [], {}
    doc = document(stack, f"notes {len(list(stack['service'].list_document_records()))}.txt")
    if everything:
        docs.VECTOR_STORE_DIR.mkdir()
        (docs.VECTOR_STORE_DIR / "data").write_bytes(b"An index from before 4.6.0")
    with monkeypatch.context() as patch:
        patch.setattr(file_replace.time, "sleep", lambda _seconds: None)
        for name in REFUSED:
            def step(path, *args, _name=name, _real=getattr(os, name), **kwargs):
                owner = by_row_bot()
                if owner:
                    key = (_name, owner, str(path))
                    tries[key] = tries.get(key, 0) + 1
                    if tries[key] == 1:
                        steps.append((_name, owner))
                    if refuse(steps.index((_name, owner)), tries[key]):
                        raise held(path)
                return _real(path, *args, **kwargs)

            patch.setattr(os, name, step)
        result = docs.clear_documents_details() if everything else docs.remove_document_details(doc["job"].id)
    return doc, result, steps


@pytest.mark.parametrize("everything", [False, True])
def test_a_hold_of_a_moment_at_every_step_never_stops_a_removal(stack, monkeypatch, everything):
    doc, result, steps = remove(stack, everything, monkeypatch, lambda _step, tries: tries == 1)
    assert result["status"] == "complete", result["failures"]
    owners = {owner for _name, owner in steps}
    assert owners >= {"remove_document_shard", "_retire_document_source", "_retire_raw_copy", "_retain_existing",
                      "_safe_remove_tree"}
    assert ("clear_documents_details" in owners) == everything
    assert not doc["live"].exists() and not doc["raw"].exists() and not doc["article"].exists()
    # The index, with the document's words in it, is deleted and not only set aside.
    assert not list((stack["docs"].DOCUMENT_INDEX_DIR / "retired").iterdir())


@pytest.mark.parametrize("owner", ["remove_document_shard", "_retire_document_source", "_retire_raw_copy",
                                   "_retain_existing"])
def test_a_hold_that_lasts_leaves_a_removal_to_be_finished(stack, monkeypatch, owner):
    _doc, _result, steps = remove(stack, False, monkeypatch)
    at = next(number for number, step in enumerate(steps) if step == ("rename", owner))
    doc, result, _steps = remove(stack, False, monkeypatch, lambda step, _tries: step == at)
    assert result["status"] == "partial" and "held" in result["failures"][0]["message"]
    result = stack["docs"].remove_document_details(doc["job"].id)
    assert result["status"] == "complete", result["failures"]
    assert not doc["raw"].exists() and not doc["article"].exists()


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to move an open file")
@pytest.mark.parametrize("which", ["live", "raw", "article"])
def test_a_file_that_is_really_open_for_a_moment(stack, monkeypatch, which):
    doc = document(stack)
    path = next(doc["live"].rglob("synthetic-vector-data")) if which == "live" else doc[which]
    scanner, rename, closing = path.open("rb"), os.rename, []

    def move(source, target):
        if not closing and (Path(source) == path or Path(source) in path.parents):
            closing.append(threading.Timer(0.1, scanner.close))
            closing[0].start()
        return rename(source, target)

    monkeypatch.setattr(os, "rename", move)
    try:
        result = stack["docs"].remove_document_details(doc["job"].id)
    finally:
        for timer in closing:
            timer.join()
        scanner.close()
    assert result["status"] == "complete" and closing, result["failures"]
    assert not path.exists()


def test_an_edited_article_is_put_back_through_a_hold(stack, monkeypatch):
    doc = document(stack)
    doc["article"].write_text("The person's own words.", encoding="utf-8")
    real, refused = os.unlink, []

    def unlink(path, *args, **kwargs):
        if by_row_bot() == "_retain_existing" and str(path) not in refused:
            refused.append(str(path))
            raise held(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(file_replace.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(os, "unlink", unlink)
    result = stack["docs"].remove_document_details(doc["job"].id)
    assert result["status"] == "complete", result["failures"]
    assert len(refused) == 2
    assert doc["article"].read_text(encoding="utf-8") == "The person's own words."
