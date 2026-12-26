"""What computer use asks before doing (D19), what it never does, and what it can't use.

Paying, buying, booking with a charge, sending, posting, deleting files,
giving an app a folder (confirming a folder picker) and changing system
settings ask first: under Ask the person decides; under Auto
the reviewer may approve what clearly matches the person's request; Hands-off
runs it. Everything else just runs, as the person's own click would.

An action is judged by the control under the pointer (its accessible name and
role, the same words the browser judges by), the app and its window, and for
keys, what the key does in that kind of app (Enter sends in a chat app,
Delete removes files in a file manager).

Row-Bot never types into a password, one-time code or card field, never
controls itself, a password manager or a protected system screen, and never
presses the keys that open other apps or the secure screen. In a terminal it
types commands, each checked as its shell tool checks one (5.3.1 A3), and
never pastes.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable, Literal

from row_bot.browser.policy import PageFacts, classify as classify_control

Kind = Literal["pay", "book", "send", "delete", "folder", "account", "settings", "unknown"]


def _words(value: object) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def _key(value: object) -> str:
    """``microsoftedge`` for "Microsoft Edge", ``msedge`` for "msedge.exe"."""

    text = _words(value).casefold()
    text = re.sub(r"\.(?:exe|app)$", "", text)
    return "".join(character for character in text if character.isalnum())


# ── Apps Row-Bot doesn't use ─────────────────────────────────────────────────

_TERMINALS = frozenset({
    "terminal", "windowsterminal", "wt", "powershell", "windowspowershell", "pwsh", "commandprompt", "cmd",
    "conhost", "openconsole", "iterm", "iterm2", "alacritty", "kitty", "wezterm", "hyper", "warp", "ghostty",
    "gnometerminal", "konsole", "xterm", "mintty", "gitbash",
})
_PASSWORD_MANAGERS = frozenset({
    "1password", "bitwarden", "keepass", "keepassxc", "lastpass", "dashlane", "keeper", "nordpass", "enpass",
    "keychainaccess", "passwords", "credentialmanager",
})
_PROTECTED_TITLES = re.compile(
    r"^\s*(?:user account control|windows security|lock screen|login window|"
    r"privacy\s*(?:&|and)\s*security|security\s*(?:&|and)\s*privacy)\s*$",
    re.IGNORECASE,
)


def own_window(app: str, title: str = "") -> bool:
    """Row-Bot's own windows (the app, its Stop bar) and Cua Driver's."""

    app_key = _key(app)
    if app_key in {"rowbot", "rowbotserver"} or "cuadriver" in app_key:
        return True
    return app_key in {"python", "pythonw"} and "rowbot" in _key(title)


OWN_WINDOW_REFUSAL = ("Row-Bot can't control its own window. To open something in Row-Bot, tell the person "
                      "where it is.")

_BROWSERS = frozenset({
    "msedge", "microsoftedge", "chrome", "googlechrome", "chromium", "firefox", "mozillafirefox", "safari",
    "brave", "bravebrowser", "arc", "opera", "vivaldi", "librewolf", "waterfox", "zen", "orion", "duckduckgo",
})
# Where a browser's window title ends its page's title: "Row-Bot - Microsoft Edge", "Row-Bot — Mozilla Firefox",
# "Row-Bot and 3 more pages - Personal - Microsoft Edge".
_PAGE_TITLE_END = re.compile(r"\s+(?:-|\u2013|\u2014)\s+|\s+and\s+\d+\s+more\s+pages?\b", re.IGNORECASE)
# An address as a browser's address bar shows it: "127.0.0.1:8197/app-v2/", "https://example.com/…".
_ADDRESS = re.compile(r"^(?:[a-z][a-z0-9+.-]*://)?(?:\[[0-9a-f:.]+\]|[a-z0-9-]+(?:\.[a-z0-9-]+)*)(?::\d+)?(?:[/?#]|$)",
                      re.IGNORECASE)
# The buttons that decide one of Row-Bot's approval cards ("Approve", "Pay £60.00", "Always allow…", "Deny").
_APPROVAL_CONTROL = re.compile(
    r"^\s*(?:approve(?:\s+for\s+then)?|deny|pay\b.*|i[\u2019']ve checked, pay again|always allow.*|allow\b.*)\s*$",
    re.IGNORECASE)


def is_browser(app: str) -> bool:
    """A web browser's window ("msedge", "chrome", "firefox", "safari"...)."""

    return _key(app) in _BROWSERS


# How a browser names itself at the end of its window's title (Edge writes "Microsoft\u200b Edge").
_BROWSER_TITLE_NAMES = frozenset({
    "microsoftedge", "googlechrome", "chromium", "mozillafirefox", "firefox", "brave", "opera", "vivaldi",
    "librewolf", "waterfox",
})
_BROWSER_TITLE_EDITIONS = ("", "beta", "dev", "canary", "nightly", "developeredition", "incognito",
                           "privatebrowsing", "inprivate")
_TITLE_PARTS = re.compile(r"\s+[-\u2013\u2014]\s+")


def _page_title(app: str, title: str) -> str:
    """The page's own title in a browser's window title, without the browser's name or the person's profile.

    "form.pdf - Profile 1 - Microsoft Edge" → "form.pdf"; "Settings - Google Chrome - Work" → "Settings";
    "Inbox — Mozilla Firefox" → "Inbox". Edge puts the profile before its name, Chrome after it. Any other
    app's title is the window's own.
    """

    if not is_browser(app):
        return title
    parts = _TITLE_PARTS.split(_words(title))
    for index in range(len(parts) - 1, 0, -1):
        if any(_key(parts[index]) == name + edition
               for name in _BROWSER_TITLE_NAMES for edition in _BROWSER_TITLE_EDITIONS):
            page = parts[:index]
            if _key(parts[index]).startswith("microsoftedge") and len(page) > 1:
                page = page[:-1]  # Edge's profile: "Profile 1", "Work", "[InPrivate]".
            return " - ".join(page)
    return title


def row_bot_title(app: str, title: str = "") -> bool:
    """A browser whose tab is titled as a Row-Bot page is ("Row-Bot", "Row-Bot presentation"): this Row-Bot or
    another one (a demo copy); only its address says which."""

    if _key(app) not in _BROWSERS:
        return False
    return _key(_PAGE_TITLE_END.split(_words(title), maxsplit=1)[0]) in {"rowbot", "rowbotpresentation"}


def _addresses(elements: Iterable[Any]) -> list[str]:
    """The addresses a window's own controls show (a browser's address bar), never the page's text."""

    found = []
    for element in elements:
        value = _words(getattr(element, "value", ""))
        if (value and not getattr(element, "in_web_content", False) and " " not in value
                and _ADDRESS.match(value) and ("." in value or ":" in value or value.casefold().startswith("localhost"))):
            found.append(value)
    return found


def own_address(elements: Iterable[Any], port: int, hosts: Iterable[str] = ()) -> bool | None:
    """Whether a window's address bar shows THIS Row-Bot, the one running the agent (R15): its own port on this
    computer (or on its own network address), or the remote address the person set up for it. Another Row-Bot
    (a demo copy on its own port) is an ordinary page. None when no address can be read."""

    import ipaddress
    from urllib.parse import urlsplit

    addresses = _addresses(elements)
    if not addresses:
        return None
    remote = {str(host).casefold() for host in hosts if host}
    for value in addresses:
        parsed = urlsplit(value if "://" in value else "http://" + value)
        try:
            host, at = (parsed.hostname or "").casefold(), parsed.port
        except ValueError:
            continue
        if parsed.netloc.casefold() in remote:
            return True
        try:
            local = host == "localhost" or ipaddress.ip_address(host).is_private
        except ValueError:
            local = False
        if local and at == port:
            return True
    return False


def approval_control(label: str) -> bool:
    """A button that decides one of Row-Bot's approval cards."""

    return bool(_APPROVAL_CONTROL.match(_words(label)))


def approves_by_key(modifiers: tuple[str, ...], key: str) -> bool:
    """Ctrl+Enter or Cmd+Enter: an approval card's Approve."""

    return key == "return" and set(modifiers) in ({"ctrl"}, {"cmd"})


def is_terminal(app: str) -> bool:
    return _key(app) in _TERMINALS


USER_FOLDER_SEARCH_REFUSAL = (
    "Row-Bot doesn't search the person's whole user folder or drive from a terminal. What Row-Bot made is in "
    "Row-Bot's Outputs: tell the person to open it there. For their own file, use workspace_find or ask them where "
    "it is.")
# Commands that search below a folder by themselves, and the switches that make a listing recursive.
_SEARCH_COMMANDS = frozenset({"find", "fd", "rg", "tree"})
_HOME = frozenset({"~", "$home", "$env:userprofile", "${env:userprofile}", "%userprofile%"})
# A word of a command: a quoted path keeps its spaces ("C:\Users\Jane Doe"), even after a switch (-Path:"…").
_COMMAND_WORD = re.compile(r"""(?:[^\s"']|"[^"]*"?|'[^']*'?)+""")
# A switch written with its value in one word: PowerShell's -Path:C:\Users, or --path=/Users.
_SWITCH_VALUE = re.compile(r"^--?[A-Za-z][\w-]*[:=](?=.)")


def _user_folder(token: str) -> bool:
    """The person's whole user folder (or everyone's), or a whole drive: "C:\\Users", "~", "$env:USERPROFILE", "/"."""

    text = _SWITCH_VALUE.sub("", token).strip("'\"")
    if text in {"/", "\\"}:
        return True
    text = text.rstrip("\\/").casefold()
    return (text in _HOME or bool(re.fullmatch(r"[a-z]:", text))
            or bool(re.fullmatch(r"(?:[a-z]:)?[\\/](?:users|home)(?:[\\/][^\\/]+)?", text)))


def searches_user_folder(command: str) -> bool:
    """Whether a terminal command searches the person's whole user folder or a whole drive recursively
    (R15: "Get-ChildItem -Path C:\\Users -Recurse …" to find a file Row-Bot made). A search in one of its folders
    ("…\\Documents\\launch") is fine."""

    for segment in re.split(r"\|\||&&|[|;]", command):
        tokens = _COMMAND_WORD.findall(segment)
        if not tokens:
            continue
        name = tokens[0].casefold().removesuffix(".exe")
        recursive = name in _SEARCH_COMMANDS or any(
            token.casefold().startswith("-rec") or token.casefold() in {"/s", "/r"} or token == "-R"
            or (token == "-r" and name in {"grep", "egrep"})
            for token in tokens[1:])
        if recursive and any(_user_folder(token) for token in tokens[1:]):
            return True
    return False


TERMINAL_PASTE_REFUSAL = ("In a terminal Row-Bot types each command, so it's checked first; it doesn't paste. "
                          "Type the command instead.")


def terminal_paste(action: str, keys: tuple[tuple[str, ...], str] | None) -> bool:
    """Whether the action pastes in a terminal (a right-click pastes in Windows terminals)."""

    if action == "right_click":
        return True
    if action != "key" or keys is None:
        return False
    modifiers, key = set(keys[0]), keys[1]
    return ((key == "v" and modifiers in ({"ctrl"}, {"ctrl", "shift"}, {"cmd"}))
            or (key == "insert" and modifiers == {"shift"}))


def unusable_app(app: str, title: str = "", *, ours: bool = True) -> str:
    """Why Row-Bot doesn't use this app, in plain words; empty when it may. Not *ours*: the window is another
    Row-Bot's (a demo copy), an ordinary app."""

    app_key = _key(app)
    if ours and own_window(app, title):
        return OWN_WINDOW_REFUSAL
    if app_key in _PASSWORD_MANAGERS:
        return "Row-Bot doesn't use password managers: the person signs in themselves."
    if _PROTECTED_TITLES.match(_words(title)):
        return "That's a protected system screen: only the person can use it."
    return ""


# ── Keys Row-Bot never presses ───────────────────────────────────────────────

_MODIFIERS = {"ctrl": "ctrl", "control": "ctrl", "shift": "shift", "alt": "alt", "option": "alt", "opt": "alt",
              "cmd": "cmd", "command": "cmd", "win": "win", "windows": "win", "super": "win", "meta": "win"}
_KEY_NAMES = {
    "enter": "return", "return": "return", "esc": "escape", "escape": "escape", "del": "delete",
    "delete": "delete", "backspace": "backspace", "bksp": "backspace", "space": "space", "spacebar": "space",
    "tab": "tab", "up": "up", "down": "down", "left": "left", "right": "right", "arrowup": "up",
    "arrowdown": "down", "arrowleft": "left", "arrowright": "right", "home": "home", "end": "end",
    "pageup": "pageup", "pgup": "pageup", "pagedown": "pagedown", "pgdn": "pagedown", "insert": "insert",
}


def parse_keys(keys: str) -> tuple[tuple[str, ...], str] | None:
    """``(("ctrl", "shift"), "s")`` for "Ctrl+Shift+S"; None when it isn't one key or chord."""

    parts = [part.strip().casefold() for part in str(keys or "").replace(" ", "").split("+")]
    if not parts or any(not part for part in parts):
        return None
    *mods, last = parts
    modifiers: list[str] = []
    for part in mods:
        modifier = _MODIFIERS.get(part)
        if modifier is None or modifier in modifiers:
            return None
        modifiers.append(modifier)
    if last in _MODIFIERS:
        if mods:
            return None
        return (), _MODIFIERS[last]
    name = _KEY_NAMES.get(last, last)
    if not (len(name) == 1 or re.fullmatch(r"f(?:[1-9]|1[0-9]|2[0-4])", name) or name in set(_KEY_NAMES.values())):
        return None
    return tuple(modifiers), name


def refused_keys(modifiers: Iterable[str], key: str) -> str:
    """Why Row-Bot doesn't press this key; empty when it may."""

    mods = set(modifiers)
    if key == "win" or "win" in mods:
        return "Row-Bot doesn't press the Windows key: it opens other apps. Use open_app to open an app."
    if mods == {"cmd"} and key == "space":
        return "Row-Bot doesn't open Spotlight: use open_app to open an app."
    if {"ctrl", "alt"} <= mods and key == "delete":
        return "Row-Bot doesn't press Ctrl+Alt+Delete: only the person uses the secure screen."
    return ""


# ── Fields Row-Bot never types into ──────────────────────────────────────────

_EDIT_ROLES = frozenset({"edit", "textfield", "textbox", "textarea", "entry", "input", "combobox", "searchfield",
                         "securetextfield", ""})
# Controls whose value is what the person, or their document, wrote.
HOLDS_WORDS = frozenset({"edit", "textfield", "textbox", "textarea", "searchfield", "combobox", "document"})
# A field's own label, clicked: it puts the caret in the field.
_LABEL_ROLES = frozenset({"text", "statictext", "label"})
_PASSWORD = re.compile(r"(?<!\w)(?:password|passcode|passphrase|pin(?: code)?)(?!\w)", re.IGNORECASE)
_CODE = re.compile(r"(?<!\w)(?:one[- ]?time (?:code|password)|verification code|security code sent|otp|2fa|"
                   r"two[- ]factor|authenticat(?:ion|or) code|sms code)(?!\w)", re.IGNORECASE)
_CARD = re.compile(r"(?<!\w)(?:card ?number|credit card|debit card|cvv2?|cvc2?|csc|security code|expiry|"
                   r"expiration(?: date)?|name on card)(?!\w)", re.IGNORECASE)

SECRET_REFUSAL = {
    "password": ("That's a password field. Row-Bot never types passwords: ask the person (ask_person) to type it "
                 "on the computer; when they answer, go on from a fresh screenshot."),
    "code": ("That's a one-time code field. The person types it: ask them (ask_person); when they answer, go on "
             "from a fresh screenshot."),
    "card": ("That's a card field. Row-Bot never types card numbers: ask the person (ask_person) to enter their "
             "card details; when they answer, go on from a fresh screenshot."),
}


def role_of(raw: object) -> str:
    """A plain role from a driver role: ``AXSecureTextField`` → ``securetextfield``, ``Button`` → ``button``."""

    role = _key(raw)
    for prefix in ("controltype", "uia", "ax"):
        if role.startswith(prefix) and len(role) > len(prefix):
            role = role[len(prefix):]
            break
    return role


def secret_field(role: object, label: object, *, clicked: bool = False) -> str:
    """``password``, ``code`` or ``card`` for a field Row-Bot never types into; empty otherwise.

    ``clicked``: the control Row-Bot clicked last, which may be the field's own label.
    """

    plain = role_of(role)
    if "secure" in plain or "password" in plain:
        return "password"
    if plain not in _EDIT_ROLES and not (clicked and plain in _LABEL_ROLES):
        return ""
    words = _words(label)
    if _CARD.search(words):
        return "card"
    if _CODE.search(words):
        return "code"
    if _PASSWORD.search(words):
        return "password"
    return ""


# ── What asks first (D19) ────────────────────────────────────────────────────

_CLICK_ROLES = {
    "button": "button", "splitbutton": "button", "popupbutton": "button", "menubutton": "button",
    "togglebutton": "switch", "hyperlink": "link", "link": "link", "menuitem": "menuitem", "checkbox": "checkbox",
    "radiobutton": "radio", "radio": "radio", "tabitem": "tab", "tab": "tab", "listitem": "option",
    "option": "option", "switch": "switch", "cell": "generic", "text": "generic", "statictext": "generic",
    "image": "generic", "group": "generic", "custom": "generic", "": "generic",
}
_SETTING_ROLES = frozenset({"button", "checkbox", "radio", "switch"})
_SETTINGS_APPS = frozenset({
    "settings", "systemsettings", "systemsettingsadminflows", "systempreferences", "controlpanel", "control",
    "registryeditor", "regedit", "groupolicyeditor", "gpedit", "devicemanager", "services", "mmc",
    "windowsupdate", "networkconnections",
})
_FILE_MANAGERS = frozenset({"explorer", "fileexplorer", "windowsexplorer", "finder"})
_MESSAGING_APPS = frozenset({
    "outlook", "newoutlook", "olk", "mail", "thunderbird", "slack", "teams", "msteams", "microsoftteams",
    "discord", "whatsapp", "telegram", "telegramdesktop", "signal", "messages", "messenger", "skype", "zoom",
    "spark", "airmail", "mailspring", "element", "wechat", "line", "viber",
})
# Mail apps send with Ctrl+Enter (Cmd+Enter), Alt+S or Cmd+Shift+D, never with Enter alone: Enter in the main
# window opens the selected mail, and in a message it starts a new line.
_MAIL_APPS = frozenset({"outlook", "newoutlook", "olk", "mail", "thunderbird", "spark", "airmail", "mailspring"})
_MAIL_SEND_KEYS = frozenset({
    (frozenset({"ctrl"}), "return"), (frozenset({"cmd"}), "return"), (frozenset({"alt"}), "s"),
    (frozenset({"cmd", "shift"}), "d"),
})
_SUBJECT_FIELD = re.compile(r"^(?:subject|add a subject)(?:\W|$)", re.IGNORECASE)
# A mail site's page: "Inbox (2) - pat@example.test - Gmail", "Mail - Pat Example - Outlook".
_MAIL_PAGE = re.compile(r"\b(?:gmail|outlook|hotmail|e?-?mail)\b", re.IGNORECASE)
_MESSAGE_FIELD = re.compile(r"message|body|reply|compose|write|type a|chat", re.IGNORECASE)
_FIELD_ROLES = frozenset({"edit", "textfield", "textarea", "combobox", "document", "text"})
# Who it goes to and what it says are what the person says yes to: whole, up to what a card can hold.
_SENT_TO_CHARS, _SENT_SUBJECT_CHARS, _SENT_MESSAGE_CHARS = 2_000, 400, 6_000
_PRICE = re.compile(r"[£$€¥₹]\s?\d|\d\s?(?:£|€|usd|gbp|eur)(?!\w)", re.IGNORECASE)
_SEARCH_FIELD = re.compile(r"search|find", re.IGNORECASE)

_QUESTIONS: dict[str, str] = {
    "pay": "Pay in {app}?",
    "book": "Book in {app}?",
    "send": "Send from {app}?",
    "delete": "Delete in {app}?",
    "folder": "Give {app} the folder {folder}?",
    "account": "Change your account in {app}?",
    "settings": "Change a setting in {app}?",
    "unknown": "Go ahead in {app}?",
}
_LABELS: dict[str, str] = {
    "pay": "Pay or buy in an app",
    "book": "Book in an app",
    "send": "Send or post from an app",
    "delete": "Delete in an app",
    # "Share" keeps it off "Allow in this chat": each folder is asked about on its own, as each send is.
    "folder": "Share a folder with an app",
    "account": "Change account settings in an app",
    "settings": "Change a setting on this computer",
    "unknown": "Act in an app whose controls Row-Bot can't read",
}
_WHAT: dict[str, str] = {
    "pay": "This can charge you.",
    "book": "This books it, and the window shows a charge.",
    "send": "This sends it from your account.",
    "delete": "This may not be undoable.",
    "folder": "This gives the app the folder: it may add it to its library, or sync, watch or change what's in it.",
    "account": "This changes your account.",
    "settings": "This changes how this computer works.",
    "unknown": "Row-Bot can't read this window's controls, so it can't tell whether this sends, pays or deletes "
               "something.",
}
RISKS: dict[str, str] = {
    "pay": "pays or buys something in an app on this computer, which can charge the person",
    "book": "books something in an app on this computer that shows a charge",
    "send": "sends or posts something from the person's account in an app on this computer",
    "delete": "deletes something in an app on this computer, which may not be undoable",
    "folder": ("gives an app on this computer one of the person's folders, which it may add to its library, sync, "
               "watch or change"),
    "account": "changes the person's account settings in an app on this computer",
    "settings": "changes a system setting on this computer",
    "unknown": ("acts in an app window whose controls Row-Bot can't read, so it may send, pay or delete something "
                "without Row-Bot knowing"),
}


@dataclass(frozen=True)
class Control:
    """The control an action lands on: its plain role and accessible name; ``password`` when Cua marks it one."""

    role: str
    label: str
    password: bool = False


@dataclass(frozen=True)
class Consequence:
    kind: Kind
    app: str
    window: str  # its title, which the card shows cut to a line (``shown_window``)
    doing: str  # 'click "Confirm and pay £60"', 'press Enter'
    # A send: who it goes to, its subject and its words, as the window shows them (S18); and what couldn't be read.
    to: str = ""
    cc: str = ""
    bcc: str = ""
    subject: str = ""
    message: str = ""
    already_there: str = ""  # what the box holds before Row-Bot types the message in it: Enter sends both
    unread: str = ""
    # More people get it than the card can name; and the fields that show nobody (Cc, Bcc).
    more: bool = False
    nobody: tuple[str, ...] = ()
    # A folder an app is given: the path the picker shows (or its name in quotes), empty when it can't be read.
    folder: str = ""
    # Something above was cut to fit the card (which says so there).
    cut: bool = False

    def question(self) -> str:
        return _QUESTIONS[self.kind].format(app=self.app, folder=_shown_path(self.folder) or "this picker shows")

    @property
    def incomplete(self) -> bool:
        """The card can't say all of it: only someone at the window can check the rest. Where no controls could be
        read it may even be a payment, and those are approved only in the app."""
        return (self.kind == "unknown" or self.more or bool(self.unread) or self.cut
                or self.shown_window != _words(self.window))

    @property
    def shown_window(self) -> str:
        return _cut(self.window, 200)

    def description(self) -> str:
        where = f'{self.app} ("{self.shown_window}")' if self.window else self.app
        sent = "".join([f" Folder: {self.folder}." if self.folder else "",
                        f" To: {self.to}." if self.to else "",
                        f" Cc: {self.cc}." if self.cc else "",
                        f" Bcc: {self.bcc}." if self.bcc else "",
                        " There are more recipients that Row-Bot can't read: check the window." if self.more else "",
                        f" No one shows in {' or '.join(self.nobody)}." if self.nobody else "",
                        f' Subject: "{self.subject}".' if self.subject else "",
                        f' The box already says: "{self.already_there}".' if self.already_there else "",
                        f' It says: "{self.message}".' if self.message else "",
                        f" Row-Bot couldn't read {self.unread}: check the window." if self.unread else ""])
        return f"Row-Bot will {self.doing} in {where}.{sent} {_WHAT[self.kind]}"

    @property
    def risk(self) -> str:
        return RISKS[self.kind]

    @property
    def moves_money(self) -> bool:
        """Paying, buying or a booking that shows a charge: only the person approves it (PAY0)."""
        return self.kind in {"pay", "book"}


@dataclass(frozen=True)
class WindowFacts:
    """What the window shows around the control (never its values)."""

    title: str = ""
    shows_price: bool = False
    card_fields: bool = False
    # A folder picker's confirm buttons (plain, casefolded labels; maybe none read); None when it isn't one.
    folder_confirms: frozenset[str] | None = None


def window_facts(title: str, labels: Iterable[str], *, folder_confirms: frozenset[str] | None = None) -> WindowFacts:
    text = list(labels)
    return WindowFacts(
        title=title,
        shows_price=any(_PRICE.search(label) for label in [title, *text]),
        card_fields=any(_CARD.search(label) for label in text),
        folder_confirms=folder_confirms,
    )


# ── Giving an app a folder (5.6, T21) ────────────────────────────────────────

# A folder picker's own confirm button: Windows' folder picker says "Select Folder", and apps relabel it. "Add a
# folder" and "Add folder" aren't: they are what opens the picker in Photos and other apps.
_FOLDER_CONFIRM = re.compile(r"^(?:(?:select|choose|pick|use|include)(?: this| the)? folder|add this folder)$",
                             re.IGNORECASE)
# A title that says the window picks a folder: Windows' "Select Folder", the older "Browse For Folder", an app's own.
_FOLDER_TITLE = re.compile(r"^(?:select|choose|pick|browse for)(?: an?| the| this)? (?:folder|directory)\b",
                           re.IGNORECASE)
# In a window whose title says so, these confirm it too (the older picker's OK, an app's relabelled button).
_TITLED_CONFIRM = re.compile(r"^(?:ok|open|select|choose|add)$", re.IGNORECASE)
_CANCEL = re.compile(r"^cancel$", re.IGNORECASE)
_FOLDER_FIELD = re.compile(r"^folder(?: name)?:?$", re.IGNORECASE)
# The picker's breadcrumb ("Address: D:\Pictures"), or its address box in edit mode ("Address", the path its value).
_ADDRESS_LABEL = re.compile(r"^address(?::\s*(?P<path>.+))?$", re.IGNORECASE)
_FILE_PATH = re.compile(r"^(?:[a-z]:(?:[\\/]|$)|\\\\|/|~[\\/])", re.IGNORECASE)
_SHOWN_FOLDER_CHARS = 120


def _plain_label(value: object) -> str:
    """A button's words as people read them: no access-key marker ("&Open") or trailing dots ("Select…")."""

    return _words(str(value or "").replace("&", "")).rstrip(".\u2026").strip()


def folder_picker(title: str, elements: Iterable[Any]) -> frozenset[str] | None:
    """A folder picker's confirm buttons (plain, casefolded labels), or None when the window isn't one (5.6, T21).

    Confirming a folder picker gives the app that folder: Photos adds it to its library, a sync or backup app copies
    it, a media app watches it. The person decides that, as they decide a send. A window is a folder picker when

    - its title says it picks a folder ("Select Folder", "Browse For Folder", "Choose a folder"); or
    - it has a button labelled as a folder picker's confirm ("Select Folder", "Choose folder", "Use this folder",
      "Add this folder", "Include folder") and a dialog's parts with it, a Cancel button or a "Folder:" field: a main
      window's "Select folder" that only opens the picker isn't one.

    Its confirm buttons are those folder buttons, and in a window whose title says it picks a folder also OK, Open,
    Select, Choose and Add. A file Open or Save dialog ("Open", "Save As", with Open and Save buttons) is none of
    this and stays as it was. A Mac's open panel, untitled and confirming with "Open" or "Choose", counts only by
    such a folder button. *elements* have ``role`` and ``label``.
    """

    listed = [(role_of(element.role), _plain_label(element.label)) for element in elements]
    buttons = [label.casefold() for role, label in listed if label and _CLICK_ROLES.get(role) == "button"]
    folder_buttons = [label for label in buttons if _FOLDER_CONFIRM.match(label)]
    if _FOLDER_TITLE.match(_plain_label(title)):
        return frozenset(folder_buttons + [label for label in buttons if _TITLED_CONFIRM.match(label)])
    dialog = any(_CANCEL.match(label) for label in buttons) or any(
        role in _EDIT_ROLES and role and _FOLDER_FIELD.match(label) for role, label in listed)
    return frozenset(folder_buttons) if folder_buttons and dialog else None


def _shown_path(path: str) -> str:
    if len(path) <= _SHOWN_FOLDER_CHARS:
        return path
    head = _SHOWN_FOLDER_CHARS // 4
    return path[:head] + "\u2026" + path[-(_SHOWN_FOLDER_CHARS - head - 1):]


_DRIVE_CRUMB = re.compile(r"\((?P<drive>[a-z]):\)$", re.IGNORECASE)
# Windows quotes the folder with straight double quotes ("Refresh "folder" (F5)"); other quotes are read too.
_QUOTES = "\"'\u201c\u201d\u2018\u2019"
_REFRESH_CRUMB = re.compile(rf"^refresh [{_QUOTES}](?P<name>[^{_QUOTES}]+)[{_QUOTES}]", re.IGNORECASE)
_UP_CRUMB = re.compile(rf"^up to [{_QUOTES}](?P<name>[^{_QUOTES}]+)[{_QUOTES}]", re.IGNORECASE)
_MARKS = dict.fromkeys(map(ord, "\u200e\u200f\u202a\u202b\u202c\u202d\u202e"))


def _breadcrumb(elements: list[Any]) -> str:
    """The folder Windows' picker is in, from its breadcrumb when Cua gives it as buttons ("DATA (D:)",
    "RowBotScratch", "cu-suite", "folder") rather than an "Address: …" label: the buttons after the drive's, in a row,
    up to the one its "Refresh '…'" button names, with its "Up to '…'" button naming the one before. Anything else
    gives "" (unread, never guessed)."""

    buttons = []
    for element in elements:
        if _CLICK_ROLES.get(role_of(element.role)) != "button":
            continue
        label = _plain_label(element.label).translate(_MARKS).strip()
        x, y, width, height = (tuple(element.bounds) + (0, 0, 0, 0))[:4]
        buttons.append((label, float(x), float(y) + float(height) / 2))
    current = next((found["name"] for label, *_ in buttons if (found := _REFRESH_CRUMB.match(label))), "")
    up = next((found["name"] for label, *_ in buttons if (found := _UP_CRUMB.match(label))), "")
    drives = [(found["drive"].upper(), x, y) for label, x, y in buttons if (found := _DRIVE_CRUMB.search(label))]
    if not current or len(drives) != 1:  # No drive button, or more than one: ambiguous, so unread.
        return ""
    drive = drives[0]
    row = sorted((x, label) for label, x, y in buttons if abs(y - drive[2]) <= 6 and x > drive[1])
    if sum(label.casefold() == current.casefold() for _x, label in row) != 1:
        return ""  # The folder's name more than once in the row (D:\\folder\\folder): which one is it in? Unread.
    crumbs: list[str] = []
    for _x, label in row:
        crumbs.append(label)
        if label.casefold() == current.casefold():
            break
    else:
        return ""
    if up and len(crumbs) >= 2 and crumbs[-2].casefold() != up.casefold():
        return ""
    if any(not crumb or any(char in crumb for char in '\\/:*?"<>|') for crumb in crumbs):
        return ""
    return f"{drive[0]}:\\" + "\\".join(crumbs)


def folder_chosen(elements: Iterable[Any]) -> dict[str, str]:
    """The folder a folder picker gives, as it shows it, for a :class:`Consequence`: ``folder`` and ``unread``.

    The "Folder:" field holds the folder chosen (a name, or a path typed in it) and the breadcrumb or address box the
    folder the picker is in: a name there is that folder inside it, and an empty field gives the folder the picker is
    in. Only a name, with no path to put it in: the name in quotes, and where it is is unread. Neither: the folder is
    unread, never guessed. *elements* have ``role``, ``label`` and ``value``.
    """

    elements = list(elements)
    name = address = ""
    for element in elements:
        role, label = role_of(element.role), _plain_label(element.label)
        if secret_field(element.role, element.label):
            continue
        if not name and role and role in _EDIT_ROLES and _FOLDER_FIELD.match(label):
            name = _words(element.value)
        found = _ADDRESS_LABEL.match(_words(element.label))
        if not address and found:
            address = _words(found.group("path") or (element.value if role in _EDIT_ROLES else ""))
    if not address:
        address = _breadcrumb(elements)
    if name and _FILE_PATH.match(name):
        return {"folder": name, "unread": ""}
    if address and _FILE_PATH.match(address):
        base = address.rstrip("\\/")
        last = re.split(r"[\\/]", base)[-1]
        if not name or last.casefold() == name.casefold():
            return {"folder": address, "unread": ""}
        separator = "/" if address.startswith(("/", "~")) else "\\"
        return {"folder": f"{base}{separator}{name}", "unread": ""}
    if name:
        return {"folder": f'"{_cut(name, 80)}"', "unread": "where it is"}
    return {"folder": "", "unread": "which folder"}


def key_words(modifiers: Iterable[str], key: str) -> str:
    names = {"return": "Enter", "escape": "Esc", "delete": "Delete", "backspace": "Backspace", "space": "Space",
             "ctrl": "Ctrl", "shift": "Shift", "alt": "Alt", "cmd": "Cmd"}
    return "+".join([names.get(part, part.upper() if len(part) == 1 else part.title())
                     for part in [*modifiers, key]])


def classify(
    action: str,
    *,
    app: str,
    window: WindowFacts,
    control: Control | None = None,
    keys: tuple[tuple[str, ...], str] | None = None,
    text: str = "",
    unread: bool = False,
) -> Consequence | None:
    """The consequence of one action, or None when it just runs.

    ``action`` is ``click``, ``double_click``, ``right_click``, ``type`` or
    ``key``. ``control`` is the control under the pointer (a click) or the
    field last clicked (typing). ``unread``: the window's read gave no controls at
    all (a driver that sent none, a remote desktop's picture), so a click, Enter or a
    typed newline may send, pay or delete without Row-Bot knowing: it asks first, as
    a Send does (fail closed).
    """

    found = _classify(action, app=app, window=window, control=control, keys=keys, text=text)
    if found is not None or not unread:
        return found
    title = window.title
    if action in {"click", "double_click"}:
        return Consequence("unknown", app, title, "click there")
    if action == "key" and keys is not None and keys[1] in {"return", "space"}:
        return Consequence("unknown", app, title, f"press {key_words(*keys)}")
    if action == "type" and "\n" in text:
        return Consequence("unknown", app, title, "type words ending with Enter")
    return None


def _classify(
    action: str,
    *,
    app: str,
    window: WindowFacts,
    control: Control | None,
    keys: tuple[tuple[str, ...], str] | None,
    text: str,
) -> Consequence | None:

    app_key = _key(app)
    title = window.title
    found_folder = _confirms_folder(action, window, control=control, keys=keys, text=text)
    if found_folder:
        return Consequence("folder", app, title, found_folder)
    if action in {"click", "double_click"} and control is not None:
        role = _CLICK_ROLES.get(role_of(control.role), "")
        if not role:
            return None
        name, shown = _words(control.label)[:160], _cut(control.label, 160)
        if app_key in _SETTINGS_APPS and role in _SETTING_ROLES and not _SEARCH_FIELD.search(name):
            return Consequence("settings", app, title, f'click "{shown}"' if name else "click there",
                               cut=shown != _words(control.label))
        # A browser's window title ends with the person's profile ("… - Profile 1 - Microsoft Edge"): only the
        # page's own title says whether it is an account page.
        found = classify_control(
            action="click", control=name, role=role,
            page=PageFacts(title=_page_title(app, title), card_fields=window.card_fields,
                           shows_price=window.shows_price),
        )
        if found is not None and found.kind in {"pay", "book", "send", "delete", "account"}:
            return Consequence(found.kind, app, title, f'click "{shown or found.control}"',
                               cut=shown != _words(control.label))
        return None
    if action == "key" and keys is not None:
        modifiers, key = keys
        pressed = f"press {key_words(modifiers, key)}"
        if app_key in _MAIL_APPS:
            if (frozenset(modifiers), key) in _MAIL_SEND_KEYS:
                return Consequence("send", app, title, pressed)
        elif app_key in _MESSAGING_APPS and key == "return" and set(modifiers) <= {"ctrl", "cmd"}:
            return Consequence("send", app, title, pressed)
        # Delete, Shift+Delete, Ctrl+Delete and Ctrl+D in File Explorer; Cmd+Delete and Cmd+Option+Delete in Finder.
        if app_key in _FILE_MANAGERS and (
            (key == "delete" and set(modifiers) <= {"shift", "ctrl"})
            or (key == "d" and set(modifiers) == {"ctrl"} and app_key != "finder")
            or (key == "backspace" and {"cmd"} <= set(modifiers) <= {"cmd", "alt"})
        ):
            return Consequence("delete", app, title, f"{pressed} on the selected files")
        if app_key in _SETTINGS_APPS and key in {"return", "space"} and not modifiers:
            return Consequence("settings", app, title, pressed)
        return None
    if action == "type":
        field = _words(control.label if control else "")
        if app_key in _MESSAGING_APPS and app_key not in _MAIL_APPS and "\n" in text:
            return Consequence("send", app, title, "type a message ending with Enter")
        if app_key in _SETTINGS_APPS and not _SEARCH_FIELD.search(field):
            return Consequence("settings", app, title, f'type into "{field}"' if field else "type there")
    return None


def _confirms_folder(
    action: str,
    window: WindowFacts,
    *,
    control: Control | None,
    keys: tuple[tuple[str, ...], str] | None,
    text: str,
) -> str:
    """What Row-Bot would do that confirms the folder picker *window* is, in words ("" for nothing that does).

    A click on one of its confirm buttons; Enter or Space (the default or focused button: Enter in its address box
    only moves to a folder, but Row-Bot can't tell where the focus is, so it asks); Alt and a confirm button's first
    letter (its access key); typed words ending with Enter.
    """

    confirms = window.folder_confirms
    if confirms is None:
        return ""
    if action in {"click", "double_click"} and control is not None:
        name = _plain_label(control.label)
        if _CLICK_ROLES.get(role_of(control.role)) == "button" and name.casefold() in confirms:
            return f'click "{name}"'
        return ""
    if action == "key" and keys is not None:
        modifiers, key = keys
        if (not modifiers and key in {"return", "space"}) or (
                set(modifiers) == {"alt"} and len(key) == 1 and any(label[:1] == key for label in confirms)):
            return f"press {key_words(modifiers, key)}"
        return ""
    if action == "type" and "\n" in text:
        return "type words ending with Enter"
    return ""


def _cut(text: str, most: int) -> str:
    """*text* on one line; one that is longer says so (in the words the approval card's own cut uses), so no place
    offers Approve as if all of it showed."""

    text = _words(text)
    if len(text) <= most:
        return text
    note = f"… (cut here: {len(text):,} characters in all)"
    return text[:most - len(note)].rstrip() + note


def what_is_sent(app: str, elements: Iterable[Any], *, typed: str = "", field: Control | None = None,
                 title: str = "", texts: Iterable[tuple[int, str]] = ()) -> dict[str, Any]:
    """Who a send goes to, its subject and its words, from the window's own fields (S18): ``to``, ``cc``, ``bcc``,
    ``more``, ``nobody``, ``subject``, ``message``, ``already_there``, ``unread`` and, when one of them is too long
    for a card, ``cut``, for a :class:`Consequence`. *elements* and *texts*:
    as ``recipients.read`` takes them; *typed* is what Row-Bot is about to type, *field* the field it clicked last,
    *title* the window's. A password, code or card field is never read.
    """

    from row_bot.computer_use import recipients  # It reads fields by this module's rules.

    elements = list(elements)
    fields = [element for element in elements
              if role_of(element.role) in _FIELD_ROLES and not secret_field(element.role, element.label)]
    labelled = [(element, _words(element.label)) for element in fields]

    who = recipients.read(elements, texts)
    subject = next((_words(element.value) for element, label in labelled
                    if _SUBJECT_FIELD.match(label) and _words(element.value)), "")
    message = ""
    if field is not None:
        message = next((element.value for element, label in labelled
                        if label and label == _words(field.label) and _words(element.value)), "")
    if not message:
        bodies = [element for element, label in labelled
                  if _MESSAGE_FIELD.search(label) and _words(element.value)
                  and not _SUBJECT_FIELD.match(label) and not recipients.kind(label)]
        if bodies:
            message = max(bodies, key=lambda element: element.bounds[2] * element.bounds[3]).value
    already_there = ""
    if typed.rstrip("\r\n"):
        message, already_there = typed.rstrip("\r\n"), message
    # A mail, in an app or on a mail site's page: its fields may be folded away.
    mail = (_key(app) in _MAIL_APPS or who.found
            or is_browser(app) and bool(_MAIL_PAGE.search(_page_title(app, title))))
    unread = [part for part, missing in (("who it goes to", mail and not who.to and "To" not in who.nobody),
                                         ("what it says", not _words(message))) if missing]
    whole = {"to": (who.to, _SENT_TO_CHARS), "cc": (who.cc, _SENT_TO_CHARS), "bcc": (who.bcc, _SENT_TO_CHARS),
             "subject": (subject, _SENT_SUBJECT_CHARS), "message": (message, _SENT_MESSAGE_CHARS),
             "already_there": (already_there, _SENT_MESSAGE_CHARS)}
    return {**{part: _cut(text, most) for part, (text, most) in whole.items()},
            "more": who.more, "nobody": who.nobody, "unread": " or ".join(unread),
            **({"cut": True} if any(len(_words(text)) > most for text, most in whole.values()) else {})}


def approval_request(consequence: Consequence) -> dict[str, Any]:
    """The approval card for one consequential action (plain words, D19)."""

    return {
        "tool": "computer",
        "label": _LABELS[consequence.kind],
        "action": consequence.kind,
        "question": consequence.question(),
        "description": consequence.description(),
        "risk_class": "high" if consequence.kind in {"pay", "delete", "settings", "unknown"} else "medium",
        "args": {"app": consequence.app, "window": consequence.shown_window, "action": consequence.doing,
                 **{name: value for name, value in (("folder", consequence.folder), ("to", consequence.to),
                                                    ("cc", consequence.cc), ("bcc", consequence.bcc),
                                                    ("subject", consequence.subject),
                                                    ("already_there", consequence.already_there),
                                                    ("message", consequence.message)) if value}},
        # A chat app can't approve it then: nobody there can check the window (``approval_messages``).
        **({"incomplete": True} if consequence.incomplete else {}),
    }
