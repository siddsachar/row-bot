"""X5: in a sandbox's own process, an email Row-Bot sends (Gmail or Outlook) is written to the sandbox's made-up
outbox and never reaches Google or Microsoft. Outside a sandbox nothing is written there, and nothing says a send
happened that didn't."""

from __future__ import annotations

import pytest

from row_bot import microsoft_account, sandbox_outbox
from row_bot.tools import gmail_tool, outlook_tool

pytestmark = pytest.mark.subsystem


class _Gmail:
    """Gmail's API as the send tool calls it; it records each send."""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    def __call__(self):
        return self

    def users(self):
        return self

    def messages(self):
        return self

    def send(self, userId: str, body: dict):  # noqa: N803 - Gmail's own parameter name
        self.sent.append(body)
        return self

    def execute(self) -> dict:
        return {"id": "msg-1"}


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    workspace = tmp_path / "box" / "workspace"
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(workspace))
    monkeypatch.setenv("ROW_BOT_SANDBOX_OF", str(tmp_path / "host"))
    return workspace


def _reads_only(method, path, **kwargs):
    """Microsoft as a sandbox may use it: the message a reply answers is read; nothing is ever sent."""
    assert method == "GET", "a sandbox never sends through Microsoft"
    if path.endswith("/m-gone"):
        raise outlook_tool.GraphError(404, "ErrorItemNotFound", "That message is gone.")
    return {"id": "m-7", "subject": "Order 12", "from": {"emailAddress": {"name": "Ana", "address": "ana@example.com"}},
            "toRecipients": [{"emailAddress": {"address": "shop@example.com"}}]}


def test_outside_a_sandbox_email_is_really_sent_and_nothing_is_written_to_an_outbox(tmp_path, monkeypatch):
    from row_bot.channels import registry

    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.delenv("ROW_BOT_SANDBOX_OF", raising=False)
    monkeypatch.setattr(registry, "_channels", {})
    gmail = _Gmail()

    said = gmail_tool._make_custom_send(gmail)(message="See you at 9.", to="sam@example.com", subject="Tomorrow")

    assert said.startswith("Message sent.") and len(gmail.sent) == 1
    assert not sandbox_outbox.active() and not sandbox_outbox.register_channels() and registry.all_channels() == []
    assert not (tmp_path / "workspace" / "outbox").exists()
    with pytest.raises(RuntimeError, match="only in a sandbox"):
        sandbox_outbox.write("Made-up email", "sam@example.com", "Tomorrow", "See you at 9.")


def test_in_a_sandbox_gmail_writes_the_email_to_the_made_up_outbox_and_sends_nothing(sandbox):
    gmail = _Gmail()

    said = gmail_tool._make_custom_send(gmail)(message="Your tea ships today.", to=["ana@example.com"],
                                               subject="Order 12")

    assert gmail.sent == []
    assert said.startswith("Sent to the outbox: outbox/")
    written = (sandbox / said.split(": ", 1)[1]).read_text(encoding="utf-8")
    assert written.startswith("# Order 12") and "to ana@example.com" in written and "Your tea ships today." in written
    assert "Email outbox · to ana@example.com" in written, "named as Outlook's are, never made up (F10)"


def test_in_a_sandbox_outlook_sends_replies_and_forwards_only_to_the_made_up_outbox(sandbox, monkeypatch):
    monkeypatch.setattr(microsoft_account, "graph", _reads_only)

    said = [outlook_tool.send_mail(to=["ana@example.com"], subject="Order 12", body="Ships today."),
            outlook_tool.reply_mail(message_id="m-7", body="Thanks, noted."),
            outlook_tool.reply_mail(message_id="m-7", body="Thanks, all.", reply_all=True),
            outlook_tool.forward_mail(message_id="m-7", to=["sam@example.com"], comment="For you."),
            outlook_tool.reply_mail(message_id="m-gone", body="Thanks.")]

    assert all(line.startswith("Sent to the outbox: outbox/") for line in said), said
    heads = [(sandbox / line.split(": ", 1)[1]).read_text(encoding="utf-8").split("\n")[:3:2] for line in said]
    assert [head[0] for head in heads] == ["# Order 12", "# Re: Order 12", "# Re: Order 12", "# Fwd: Order 12",
                                         "# Reply to m-gone"]
    assert [head[1].split(" · ")[1] for head in heads] == [
        "to ana@example.com", "to Ana <ana@example.com>", "to Ana <ana@example.com>, shop@example.com",
        "to sam@example.com", "to the sender"]
