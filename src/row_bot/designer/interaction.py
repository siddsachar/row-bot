"""Designer — interactive iframe bridge for click feedback and inline editing.

Injects JavaScript into the preview iframe to enable:
  1. Hover highlight on elements
  2. Click-to-select with element info sent via postMessage
  3. Double-click text to edit inline (contenteditable)
  4. Text edits sent back via postMessage for HTML patching

The React client receives and validates these messages
(frontend/src/features/panels/artifact-bridge.ts).
"""

from __future__ import annotations

import json
import logging
import re

from bs4 import BeautifulSoup, Tag

from row_bot.brand import APP_BRAND_ACCENT

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# BRIDGE JS  (injected into iframe srcdoc)
# ═══════════════════════════════════════════════════════════════════════

BRIDGE_JS = r"""
<script>
(function() {
    // Avoid double-init if srcdoc is set multiple times
    if (window.__rowBotBridge) return;
    window.__rowBotBridge = true;

    // ── State ─────────────────────────────────────────────────────
    var selectedEl = null;
    var editingEl = null;
    var plainTextEdits = false;
    var highlightOutline = '2px solid rgba(37,99,235,0.6)';
    var selectOutline = '2px solid #2563EB';
    var origOutlineMap = new WeakMap();
    // Two presses on one text within this time edit it, whatever the browser makes of them: touch and a
    // browser whose focus moved in between may give no dblclick. As slow as systems let a double-click be.
    var DOUBLE_PRESS_MS = 900;
    // The ask box shows at once, but takes the keyboard only when no second press followed.
    var ASK_AFTER_MS = 500;
    var lastPress = null;
    var askTimer = 0;
    // A second tap is ours, not the browser's zoom.
    document.documentElement.style.touchAction = 'manipulation';

    // ── Helpers ───────────────────────────────────────────────────
    function getXPath(el) {
        if (el === document.body) return '/html/body';
        var parts = [];
        while (el && el.nodeType === 1) {
            var idx = 1;
            var sib = el.previousSibling;
            while (sib) {
                if (sib.nodeType === 1 && sib.tagName === el.tagName) idx++;
                sib = sib.previousSibling;
            }
            parts.unshift(el.tagName.toLowerCase() + '[' + idx + ']');
            el = el.parentNode;
        }
        return '/' + parts.join('/');
    }

    function isEditable(el) {
        if (!el || el.nodeType !== 1) return false;
        // The panel marks the text it can save; every other element only selects.
        if (plainTextEdits && (el.children.length !== 0 || !el.hasAttribute('data-row-bot-text') ||
            !/^[a-f0-9]{64}$/.test(el.getAttribute('data-row-bot-element-id') || ''))) return false;
        var tag = el.tagName.toLowerCase();
        // Never treat structural roots or media as text-editable.
        if (['html','body','head','script','style','img','video','audio',
             'iframe','svg','canvas','input','textarea','select','picture',
             'source'].indexOf(tag) >= 0) return false;
        // Known text-bearing tags are always editable.
        var known = ['h1','h2','h3','h4','h5','h6','p','span','a','li','td','th',
                     'label','figcaption','blockquote','button','dt','dd',
                     'strong','em','b','i','small','code','pre','caption',
                     'summary','figcaption'];
        if (known.indexOf(tag) >= 0) return true;
        // Leaf text containers (e.g. a <div> holding only a label/email/etc.)
        // are also editable so template copy wrapped in div/section still
        // accepts double-click-to-edit.
        if (el.children && el.children.length === 0) {
            var txt = (el.textContent || '').trim();
            return txt.length > 0;
        }
        return false;
    }

    // How the element looks now, for the panel's controls to start from.
    var LOOK = ['font-family', 'font-size', 'font-weight', 'line-height', 'letter-spacing', 'color',
                'text-align', 'background-color', 'border-top-left-radius', 'border-top-style',
                'border-top-width', 'border-top-color', 'opacity', 'width', 'height', 'padding-top',
                'margin-top', 'row-gap', 'object-fit', 'object-position'];

    function getLook(el) {
        var computed = window.getComputedStyle(el), look = {};
        LOOK.forEach(function(key) {
            look[key] = String(computed.getPropertyValue(key) || '').substring(0, 128);
        });
        return look;
    }

    function getElementInfo(el) {
        var rect = el.getBoundingClientRect();
        var assetRoot = el.closest('[data-row-bot-id]');
        var elementRoot = el.closest('[data-row-bot-element-id]');
        return {
            tag: el.tagName.toLowerCase(),
            text: (el.textContent || '').substring(0, 200),
            className: el.className || '',
            id: el.id || '',
            assetId: assetRoot ? assetRoot.getAttribute('data-row-bot-id') || '' : '',
            assetKind: assetRoot ? assetRoot.getAttribute('data-row-bot-kind') || '' : '',
            elementId: elementRoot ? elementRoot.getAttribute('data-row-bot-element-id') || '' : '',
            xpath: getXPath(el),
            rect: {x: rect.x, y: rect.y, w: rect.width, h: rect.height},
            style: getLook(el)
        };
    }

    function clearSelection() {
        if (selectedEl && selectedEl !== editingEl) {
            selectedEl.style.outline = origOutlineMap.get(selectedEl) || '';
        }
        selectedEl = null;
    }

    function selectElement(el) {
        clearSelection();
        selectedEl = el;
        if (!origOutlineMap.has(el)) {
            origOutlineMap.set(el, el.style.outline || '');
        }
        el.style.outline = selectOutline;
    }

    // ── Hover highlight ───────────────────────────────────────────
    document.addEventListener('mouseover', function(e) {
        var el = e.target;
        if (el === document.body || el === document.documentElement) return;
        if (el === editingEl || el === selectedEl) return;
        if (!origOutlineMap.has(el)) {
            origOutlineMap.set(el, el.style.outline || '');
        }
        el.style.outline = highlightOutline;
    }, true);

    document.addEventListener('mouseout', function(e) {
        var el = e.target;
        if (el === selectedEl || el === editingEl) return;
        el.style.outline = origOutlineMap.get(el) || '';
    }, true);

    // ── The ask box ───────────────────────────────────────────────
    function ask(text) {
        clearTimeout(askTimer);
        askTimer = 0;
        window.parent.postMessage({type: 'element-ask', detail: {text: text || ''}}, '*');
    }

    // A press begins: wait again, it may be the second one of a double-click.
    document.addEventListener('pointerdown', function() {
        if (!askTimer) return;
        clearTimeout(askTimer);
        askTimer = setTimeout(ask, ASK_AFTER_MS);
    }, true);

    // ── Click → select + send info ───────────────────────────────
    document.addEventListener('click', function(e) {
        if (editingEl) return;  // don't interfere with editing
        e.preventDefault();
        e.stopPropagation();
        var el = e.target;
        clearTimeout(askTimer);
        askTimer = 0;
        var again = lastPress && lastPress.el === el && e.timeStamp - lastPress.at <= DOUBLE_PRESS_MS;
        lastPress = {el: el, at: e.timeStamp};
        if (el === document.body || el === document.documentElement) {
            clearSelection();
            return;
        }
        if (again && isEditable(el)) {
            startEdit(el);
            return;
        }
        selectElement(el);
        window.parent.postMessage({
            type: 'element-click',
            detail: getElementInfo(el)
        }, '*');
        if (isEditable(el)) askTimer = setTimeout(ask, ASK_AFTER_MS);
        else ask();
    }, true);

    // ── Keyboard shortcuts outside inline editing ─────────────────
    document.addEventListener('keydown', function(e) {
        if (editingEl) return;
        // Typed before the ask box has the keyboard: it is the start of the request.
        if (selectedEl && e.key && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
            e.preventDefault();
            e.stopPropagation();
            ask(e.key);
            return;
        }
        if (e.repeat) return;
        if (!(e.ctrlKey || e.metaKey)) return;

        var key = (e.key || '').toLowerCase();
        if (key !== 'z') return;

        e.preventDefault();
        e.stopPropagation();
        window.parent.postMessage({
            type: e.shiftKey ? 'designer-redo-shortcut' : 'designer-undo-shortcut'
        }, '*');
    }, true);

    // ── Double-click → inline text edit ──────────────────────────
    document.addEventListener('dblclick', function(e) {
        if (editingEl) return;  // the second click started it; inside the text it selects a word
        var el = e.target;
        if (!isEditable(el)) return;
        e.preventDefault();
        e.stopPropagation();
        startEdit(el);
    }, true);

    function startEdit(el) {
        clearTimeout(askTimer);
        askTimer = 0;
        lastPress = null;
        editingEl = el;
        var oldHTML = el.innerHTML;
        var oldPlainText = el.textContent || '';
        el.setAttribute('contenteditable', 'true');
        el.style.outline = '2px solid __ROW_BOT_BRAND_ACCENT__';
        el.style.outlineOffset = '2px';
        el.focus();

        window.parent.postMessage({
            type: 'edit-start',
            detail: getElementInfo(el)
        }, '*');

        // On blur → finish editing
        function finishEdit() {
            el.removeEventListener('blur', finishEdit);
            el.removeEventListener('keydown', onKey);
            el.removeAttribute('contenteditable');
            el.style.outline = origOutlineMap.get(el) || '';
            el.style.outlineOffset = '';
            editingEl = null;

            var newHTML = el.innerHTML;
            if (newHTML !== oldHTML) {
                var proposal = {
                    type: 'text-edit',
                    detail: {
                        xpath: getXPath(el),
                        tag: el.tagName.toLowerCase(),
                        oldText: plainTextEdits ? oldPlainText : oldHTML,
                        newText: plainTextEdits ? (el.textContent || '') : newHTML,
                        elementInfo: getElementInfo(el)
                    }
                };
                if (plainTextEdits && new TextEncoder().encode(JSON.stringify(
                    Object.assign({}, identity, proposal))).length > 16384) {
                    el.innerHTML = oldHTML;
                    window.parent.postMessage({type: 'edit-unavailable', detail: {code: 'text_too_large'}}, '*');
                    return;
                }
                window.parent.postMessage(proposal, '*');
            } else {
                window.parent.postMessage({type: 'edit-cancel'}, '*');
            }
        }

        function onKey(ke) {
            if (ke.key === 'Escape') {
                el.innerHTML = oldHTML;
                el.blur();
            } else if (ke.key === 'Enter' && !ke.shiftKey) {
                ke.preventDefault();
                el.blur();
            }
        }

        el.addEventListener('blur', finishEdit);
        el.addEventListener('keydown', onKey);
    }

})();
</script>
"""
BRIDGE_JS = BRIDGE_JS.replace("__ROW_BOT_BRAND_ACCENT__", APP_BRAND_ACCENT)


def bridge_script(plain_text: bool = False) -> str:
    """The exact executable bridge text.

    It is static, so the React client's page policy can allow it by hash
    (srcdoc frames inherit that policy); the per-preview identity travels in
    the JSON block right before it, which is data and never executes.
    """
    source = BRIDGE_JS.strip()
    source = source[len("<script>"):-len("</script>")]
    source = source.replace("window.parent.postMessage(", "sendToOwner(")
    if plain_text:
        source = source.replace("var plainTextEdits = false;", "var plainTextEdits = true;", 1)
    return source.replace("(function() {", "(function() {\n"
        "const config = document.currentScript && document.currentScript.previousElementSibling;\n"
        "const identity = config && config.type === 'application/json' ? JSON.parse(config.textContent || '{}') : {};\n"
        "function sendToOwner(message) { window.parent.postMessage("
        "Object.assign({}, identity, message), '*'); }\n", 1)


def bridge_script_csp_sources() -> str:
    """Digests of both bridge variants for the client page policy."""
    import base64
    import hashlib

    return " ".join("'sha256-" + base64.b64encode(hashlib.sha256(bridge_script(plain).encode("utf-8")).digest())
                    .decode("ascii") + "'" for plain in (False, True))


def inject_bridge_js(html: str, *, preview_id: str = "", revision: str = "",
                     capability: str = "", plain_text: bool = False) -> str:
    """Inject the interaction bridge JS into page HTML.

    Inserts before </body> if present, otherwise appends. Call after any HTML
    sanitation so the executable text stays byte-identical to its digest.
    """
    if not preview_id or not revision or not capability:
        return html
    identity = json.dumps({"previewId": preview_id, "revision": revision,
                           "capability": capability})
    identity = identity.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    bridge_js = ('<script type="application/json" data-row-bot-bridge="1">' + identity + "</script>"
                 '<script data-row-bot-bridge="1">' + bridge_script(plain_text) + "</script>")
    if "</body>" in html.lower():
        # Insert before </body>
        idx = html.lower().rfind("</body>")
        return html[:idx] + bridge_js + html[idx:]
    return html + bridge_js


# ═══════════════════════════════════════════════════════════════════════
# PARENT-SIDE MESSAGE VALIDATION
# ═══════════════════════════════════════════════════════════════════════

def validate_bridge_event(data: object, *, preview_id: str, revision: str,
                          capability: str) -> bool:
    """Validate the exact current bounded authoring event before invoking edits."""
    if not isinstance(data, dict) or set(data) - {
        "msgType", "detail", "previewId", "revision", "capability",
    }:
        return False
    if (not capability or data.get("previewId") != preview_id
            or data.get("revision") != revision or data.get("capability") != capability):
        return False
    detail = data.get("detail", {})
    if not isinstance(detail, dict):
        return False
    try:
        if len(json.dumps(data)) > 16384:
            return False
    except (TypeError, ValueError):
        return False
    kind = data.get("msgType")
    if kind in {"designer-undo-shortcut", "designer-redo-shortcut", "edit-cancel"}:
        return not detail
    if kind == "text-edit":
        return (set(detail) <= {"xpath", "tag", "oldText", "newText", "elementInfo"}
                and all(isinstance(detail.get(k), str) for k in ("xpath", "tag", "oldText", "newText"))
                and detail["xpath"].startswith("/html")
                and isinstance(detail.get("elementInfo", {}), dict))
    if kind in {"element-click", "edit-start"}:
        look = detail.get("style", {})
        return (set(detail) <= {"tag", "text", "className", "id", "assetId", "assetKind", "elementId", "xpath", "rect",
                                "style"}
                and all(isinstance(detail.get(k), str) for k in ("tag", "xpath"))
                and detail["xpath"].startswith("/html")
                and all(isinstance(v, str) for k, v in detail.items() if k not in {"rect", "style"})
                and isinstance(detail.get("rect", {}), dict)
                and isinstance(look, dict) and all(isinstance(v, str) for v in look.values()))
    return False


# ═══════════════════════════════════════════════════════════════════════
# HTML PATCHING  (apply inline text edits to page HTML)
# ═══════════════════════════════════════════════════════════════════════

_XPATH_PART_RE = re.compile(r"(?P<tag>[a-zA-Z0-9_-]+)(?:\[(?P<index>\d+)\])?")


def _find_tag_by_xpath(soup: BeautifulSoup, xpath: str) -> Tag | None:
    """Resolve the absolute XPath emitted by the preview bridge."""

    if not xpath.startswith("/"):
        return None

    current: Tag | BeautifulSoup = soup
    for part in [segment for segment in xpath.split("/") if segment]:
        match = _XPATH_PART_RE.fullmatch(part)
        if match is None:
            return None
        tag_name = match.group("tag").lower()
        index = int(match.group("index") or "1") - 1
        children = [child for child in current.children if isinstance(child, Tag) and child.name == tag_name]
        if index < 0 or index >= len(children):
            return None
        current = children[index]
    return current if isinstance(current, Tag) else None


def _replace_tag_inner_html(tag: Tag, new_text: str) -> None:
    """Replace a tag's inner HTML while preserving the outer element."""

    fragment_soup = BeautifulSoup(new_text, "html.parser")
    container = fragment_soup.body or fragment_soup
    tag.clear()
    nodes = list(container.contents)
    if not nodes and new_text:
        tag.append(new_text)
        return
    for node in nodes:
        tag.append(node)


def _normalized_html_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _matches_old_content(tag: Tag, tag_name: str, old_text: str) -> bool:
    """Check whether a candidate tag matches the bridge's original content."""

    if tag.name != tag_name:
        return False
    if tag.decode_contents() == old_text:
        return True

    normalized_old = _normalized_html_text(old_text)
    if _normalized_html_text(tag.decode_contents()) == normalized_old:
        return True

    old_plain_text = BeautifulSoup(old_text, "html.parser").get_text(" ", strip=True)
    return bool(old_plain_text) and _normalized_html_text(tag.get_text(" ", strip=True)) == _normalized_html_text(old_plain_text)

def has_text_element(html: str, tag: str, text: str) -> bool:
    """Whether a page still has a *tag* element that reads exactly *text*."""
    soup = BeautifulSoup(html, "html.parser")
    return any(_matches_old_content(candidate, tag, text) for candidate in soup.find_all(tag))


def patch_html_text(html: str, xpath: str, tag: str,
                    old_text: str, new_text: str) -> str:
    """Apply a text edit from the inline editor to the page HTML.

    Tries the exact XPath from the preview bridge first, then falls back to
    tag/content matching before using a final string replacement.
    """
    soup = BeautifulSoup(html, "html.parser")
    target = _find_tag_by_xpath(soup, xpath) if xpath else None
    if target is not None and target.name == tag:
        _replace_tag_inner_html(target, new_text)
        return str(soup)

    for candidate in soup.find_all(tag):
        if _matches_old_content(candidate, tag, old_text):
            _replace_tag_inner_html(candidate, new_text)
            return str(soup)

    # Fallback: simple string replacement of old_text → new_text within the HTML
    if old_text in html:
        return html.replace(old_text, new_text, 1)

    logger.warning("Could not patch HTML: tag=%s, old_text=%.50s", tag, old_text)
    return html
