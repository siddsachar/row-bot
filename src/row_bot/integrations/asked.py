"""Which apps a message asks to do something in, for the line that names them to the model before it picks a tool.

Stricter than ``apps.named``, which reads a need the model already wrote: this reads whatever a person types, and a
wrong name brings a card nobody asked for. In doubt it says nothing; the prompt's standing rule still applies."""
from __future__ import annotations

import re

from row_bot.integrations import apps

# Names the directory doesn't mark as everyday words that are ones all the same ("cut me some slack").
_ALSO_WORDS = frozenset("asana basecamp discord google miro notion playwright postman salesforce sentry slack telegram "
                        "terraform".split())
_PLACES = frozenset("from in into on through to using via".split())
_OURS = frozenset({"my", "our"})
_SMALL = frozenset("a about account all and any app are as at before by for from if in into is it my not now on or our "
                   "please so that the then this to today tomorrow using via was when where with yesterday".split())
# Text that isn't the person asking: code, and anything in quotation marks longer than a title. Read on the whole
# message, so each pattern passes over a character once: what is left out between two marks is every mark there is.
_CODE = re.compile(r"`[^`\n]*`")
_QUOTED = re.compile(r"[\"“«][^\"“”«»\n]*[\"”»]")
_ADDRESS = re.compile(r"\w\.[a-z]{2}")
_SENTENCE_ENDS = re.compile(r"[.!?]+(?=\s|$)|\n")
_GOES_THERE = re.compile(r"\b(?:open|visit|browse|go to|look at)\s+$", re.IGNORECASE)  # "go to fly.io": the page.
_HANDED_OVER = re.compile(r"\A([^\n:]{0,160}\b(?:this|these|following|below)\b[^\n:]{0,60})[:\n].*", re.DOTALL)
_MOST = 400  # One request is a sentence or two; in a longer message only its first and last lines ask.
# A question about apps, advice, or work on words: nothing to do in an account.
_ABOUT_THEM = re.compile(
    r"^\W*(?:(?:please|hey|hi|ok|so|can you|could you|would you)\W+)*(?:compare|explain|describe|define|teach|translate|proofread|"
    r"rewrite|rephrase|should (?:i|we)|is (?:it|there)|are there|which (?:is|one|of these)|pros and cons|"
    r"what(?:['’]s| is| are) the (?:differences?|best|cheapest|point)|how (?:do|can|would|should|to)\b(?! you)|why\b)", re.IGNORECASE)
# The person says how: a browser, a website, the command line. "On my Webflow website" is the work, not the way.
_THEIR_WAY = re.compile(
    r"\b(?:in|on|with|via|using|use|through|from|open|run|search|browse|visit|check|to|at)\s+(?!(?:my|our)\b)(?:[\w'’.-]+\s+){0,3}?"
    r"(?:browser|website|web ?page|web|command[- ]line|terminal|shell|powershell|cli|curl|gh|glab)\b", re.IGNORECASE)
_WRITES_CODE = re.compile(r"\b(?:write|build|create|make|code|implement|debug|fix|refactor)\b[^.!?]{0,40}\b(?:code|script|function|"
                          r"program|class|component|snippet|sdk|tests?|bot|clone|wrapper|integration)\b", re.IGNORECASE)
_CODE_VERBS = frozenset("build code debug fix implement install refactor run start write".split())
# What stands right before a name that is only talked about: "about Notion", "is GitLab", "at Stripe", "without Canva".
_TALKED_OF = re.compile(
    r"(?:\bfor\s+(?:(?:a|an|my|new|our|the)\s+)*"  # "names for my new Shopify store"
    r"|\b(?:about|at|between|by|like|than|versus|vs\.?|compared (?:to|with)|alternatives? (?:to|for)|instead of)\s+(?:the\s+)?"
    r"|(?:^\W*(?:and |but |so )?|\b(?:what|who|how|where|when|which|how much)\b[^.!?]{0,30})(?:['’]s|\b(?:is|are|does|do|did|can|could|will|"
    r"would|was|has|should))\s+"
    r"|\b(?:do not|don['’]?t|never|without|not|no|stop)\b[^.!?;]{0,40})$", re.IGNORECASE)
# And right after it: its own API or prices, a file it made, a choice between two.
_TALKED_OF_NEXT = re.compile(r"\s*(?:['’]s\s+)?(?:alternatives?|apis?|cli|clone|competitors?|docs|documentation|down|export|logo|outage|"
                             r"pricing|sdk|shares|stock|tutorial|versus|vs)\b", re.IGNORECASE)
_IS_IT = re.compile(r"\b(?:is|isn['’]t|has|did)\s+(?:my\s+|the\s+)?$", re.IGNORECASE)
_READY = re.compile(r"[^.!?\n]{0,24}\b(?:available|connect(?:ed|ing)?|ready|set up|signed in|working)\b", re.IGNORECASE)
_WEB_SEARCH = re.compile(r"\bgoogle(?= (?:for|how|it|that|the|this|what|when|where|who|why)\b)|(?i:\b(?:search|ask|check)"
                         r"(?: on| in)? google\b)(?! (?:[A-Z]|calendar|docs|drive|mail|photos|sheets))")


# Words to pass on: "email Priya that GitHub is down", "tell the team that we moved to Notion"; not "email me", "post that in Slack".
_SAID = re.compile(
    r"\b(?:say|announce|mention|remind\s+\w+|(?:tell|email|message|text|dm|notify|inform|warn|write(?:\s+to)?|reply(?:\s+to)?|let)\s+"
    r"(?!(?:me|us)\b)(?:[\w'’-]+\s+){0,3}[\w'’-]+)\s+that\b", re.IGNORECASE)
_STATED = re.compile(r"\s*(?:['’]s\s+(?:been|down|not|ready)|(?:is|are|was|were|has|have|had|will|went|isn['’]t|hasn['’]t|won['’]t|can['’]t|"
                     r"doesn['’]t|didn['’]t)\b)", re.IGNORECASE)
_TELLS = re.compile(r"\b(?:tell|email|message|text|dm|notify|inform|warn|remind|let|post|say|announce)\s+(?!(?:me|us)\b)", re.IGNORECASE)
# A file the person gave Row-Bot: "the Figma file I uploaded"; where to put one is still the app ("the attached report to Box").
_GIVEN = re.compile(r"\battached\b|\b(?:i|we)(?:['’]ve|\s+have)?\s+(?:just\s+)?(?:uploaded|pasted|dropped|sent\s+you|gave\s+you|"
                    r"shared\s+(?:here|with\s+you))\b", re.IGNORECASE)
_PUTS = frozenset("in into on through to using via with".split())
_MOST_NAMES = 12  # More places than that is a list, or a word said over and over.


# What an order starts with besides the actions apps list as their jobs.
_ORDERS = frozenset("assign bring clean comment connect copy deactivate disable duplicate enable follow give invite invoice merge mute "
                    "pin point resend revoke rotate sort star sync tell unsubscribe".split())


def _asks(sentence: str) -> bool:
    """Whether a sentence asks for something: a question or an order, never news ("The Slack bot is running")."""
    if sentence.rstrip().endswith("?"):
        return True
    opening = re.match(r"\W*(?:in|on|from|using|with|via)\b[^,]{1,40},", sentence, re.IGNORECASE)  # "In Linear, create an issue".
    first, known = apps.first_action(sentence[opening.end():] if opening else sentence)
    return known or first in _ORDERS


def _not_asked(text: str) -> str:
    """A text without what isn't the person asking; an app whose name is an address (monday.com) stays."""
    def quoted(hit: re.Match) -> str:
        return " " if len(hit.group().split()) > 3 else hit.group()

    def kept(line: str) -> str:
        words = _QUOTED.sub(quoted, _CODE.sub(" ", line)).split()
        for at, word in enumerate(words):
            if _ADDRESS.search(word):
                name = word.strip(".,;:!?()")
                named = len(name) < 40 and any(hit.span() == (0, len(name)) for _, hit in apps.names_in(name))
                if not named or _GOES_THERE.search(" ".join(words[max(0, at - 2):at]) + " "):
                    words[at] = " "
        return " ".join(words)
    outside = " ".join(text.split("```")[::2])
    return "\n".join(kept(line) for line in outside.split("\n") if not line.lstrip().startswith(">"))


def _own_words(message: str) -> str:
    """What the person asks, without what they pasted, quoted or handed over."""
    text = _HANDED_OVER.sub(r"\1", str(message or "")[:20_000].strip())
    text = _WEB_SEARCH.sub(" ", _not_asked(text)).strip()
    if len(text) > _MOST:
        lines = [line.strip() for line in text.split("\n") if line.strip()]
        text = "\n".join(line for line in dict.fromkeys((lines[0], lines[-1])) if len(line) <= _MOST) if lines else ""
    return text


def _everyday_word(app: apps.App, name: str, before: list[str], after: list[str], sentence: str, paused: bool) -> bool:
    """Whether a name that is also a word is the app here: its place in the sentence says so, never the word alone.
    ``paused``: a comma or the like comes right after it, so the next word says nothing of it ("In Asana, make a task")."""
    last, following = before[-1] if before else "", after[0] if after and not paused else ""
    if following and following not in _SMALL and following.isalpha() and not apps.on_topic(app, following):
        return False  # "Linear regression", "Front door", "in Plain text".
    if len(app.name) < 3 and last not in _OURS and not apps.on_topic(app, sentence):
        return False  # "Solve for X".
    if last in _OURS or last in _PLACES:
        # In small letters a word needs more: "slack" after "on" is the app, "a box" or "in square" isn't.
        return name == app.name or not app.ordinary_name or apps.on_topic(app, sentence)
    if name != app.name or not before:
        return False
    return apps.on_topic(app, after[0] if after else sentence)


def apps_checked(message: str) -> list[apps.App]:
    """The apps a person's message asks about being ready ("Is Langfuse ready to use?"): only for one added here."""
    text = _own_words(message)
    hits = apps.names_in(text)
    return list({app.id: app for app, hit in (hits if len(hits) <= _MOST_NAMES else ())
                 if (hit.group() == app.name or not app.ordinary_name)
                 and _IS_IT.search(text, 0, hit.start()) and _READY.match(text, hit.end())}.values())


def apps_talked_of(message: str) -> list[apps.App]:
    """The apps a person's own words name, whatever they say of them; not one in what they pasted."""
    text = _own_words(message)
    return apps.named(text) if len(apps.names_in(text)) <= _MOST_NAMES else []


def apps_asked(message: str) -> list[apps.App]:
    """The apps a person's message asks to look something up or do something in, by the names they typed."""
    text = _own_words(message)
    if not text or _ABOUT_THEM.match(text) or _THEIR_WAY.search(text) or _WRITES_CODE.search(text):
        return []
    found: dict[str, apps.App] = {}
    hits = apps.names_in(text)
    for app, hit in hits if len(hits) <= _MOST_NAMES else ():
        if set(app.domains) <= {"modelcontextprotocol.io"}:
            continue  # Git, files and web pages: Row-Bot's own work on this computer.
        start = max((end.end() for end in _SENTENCE_ENDS.finditer(text, 0, hit.start())), default=0)
        ends = _SENTENCE_ENDS.search(text, hit.end())
        ahead, behind = text[start:hit.start()], text[hit.end():ends.end() if ends else len(text)]
        if not _asks(ahead + hit.group() + behind):
            continue
        if _TALKED_OF.search(ahead) or _TALKED_OF_NEXT.match(behind):
            continue
        before, after = re.findall(r"\w+", ahead.casefold()), re.findall(r"\w+", behind.casefold())
        place = next((word for word in reversed(before) if word not in _OURS), "")
        if _SAID.search(ahead) or _STATED.match(behind) and (place not in _PLACES or _TELLS.search(ahead)):
            continue  # In what is to be said, or what a statement is about.
        if place not in _PUTS and _GIVEN.search(ahead + " " + behind):
            continue
        if before[-1:] == ["of"] and not (after and apps.on_topic(app, after[0])):
            continue  # "the founder of Stripe".
        if app.category in {"developer", "data"} and set(before[:3]) & _CODE_VERBS and before[-1] not in _PLACES:
            continue  # "write a Playwright test", "run terraform plan": work on this computer.
        word = app.ordinary_name or app.name.casefold() in _ALSO_WORDS
        alone = "connect" in before and {*before, *after} <= {"connect", "me", "my", "the", "please", "app", "account", "to"}
        if word and not alone and not _everyday_word(app, hit.group(), before, after, ahead + " " + behind,
                                                       behind.lstrip()[:1] in {",", ":", ";", "–", "—"}):
            continue
        found.setdefault(app.id, app)
    return list(found.values()) if len(found) <= 3 else []  # More than three is a list of apps, not a request.
