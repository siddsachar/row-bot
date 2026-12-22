"""The page as the agent reads it (N12-A): a short outline whose refs stay the same.

Refs survive re-renders and new documents (Chromium renumbers its own), name the same control
when the page shows it again, and a ref that's gone says what it was. Layout noise is dropped
and the outline is cut at a size a model can afford.
"""

from __future__ import annotations

import pytest

from row_bot.browser.snapshot import RefMap, compact

pytestmark = pytest.mark.subsystem

STEP_ONE = """- document [ref=e1]:
  - generic [active] [ref=e2]:
    - heading "What's the problem?" [level=1] [ref=e3]
    - generic [ref=e4]:
      - radio "Leak" [ref=e5]
      - text: Leak
      - radio "Boiler not working" [ref=e6]
      - button "Next" [ref=e8] [cursor=pointer]
      - link "Help" [ref=e9] [cursor=pointer]:
        - /url: /help
      - generic [ref=e10] [cursor=pointer]: Chat with us
    - iframe [ref=e11]:
      - button "Accept cookies" [ref=f1e2]"""


def test_the_outline_keeps_what_the_agent_acts_on_and_drops_layout():
    text, controls = compact(STEP_ONE, RefMap())

    assert text.splitlines() == [
        '- heading "What\'s the problem?" [level=1]',
        '- radio "Leak" [ref=e1]',
        "- text: Leak",
        '- radio "Boiler not working" [ref=e2]',
        '- button "Next" [ref=e3]',
        '- link "Help" [ref=e4]:',
        "  - /url: /help",
        "- generic [ref=e5]: Chat with us",  # Clickable, so it keeps a ref.
        "- iframe:",
        '  - button "Accept cookies" [ref=e6]',
    ]
    assert controls == 6


def test_a_control_with_a_colon_or_quote_in_its_name_gets_a_ref_that_works():
    """Playwright puts such a head in single quotes: its ref was the page's own, which no click could find."""
    refs = RefMap()
    text, controls = compact("""- 'button "Approvals: Ask" [ref=e400] [cursor=pointer]'
- 'button "Today''s plan: \\"A\\"" [ref=e401]':
  - text: Today
- 'link "Total: 5" [ref=e402]': five""", refs)

    assert text.splitlines() == [
        '- button "Approvals: Ask" [ref=e1]', '- button "Today\'s plan: \\"A\\"" [ref=e2]:', "  - text: Today",
        '- link "Total: 5" [ref=e3]: five']
    assert controls == 3 and refs.page_ref("e1") == "e400" and refs.page_ref("e400") is None


def test_a_ref_stays_through_a_re_render_and_a_new_document():
    refs = RefMap()
    compact(STEP_ONE, refs)
    # The page re-rendered the button (Chromium gave it a new ref), then a new document renumbered frames.
    re_rendered = STEP_ONE.replace('button "Next" [ref=e8]', 'button "Next" [ref=e14]')
    text, _ = compact(re_rendered, refs)
    assert '- button "Next" [ref=e3]' in text and refs.page_ref("e3") == "e14"

    next_page = '- main [ref=f1e1]:\n  - combobox "Room" [ref=f1e4]\n  - button "Next" [ref=f1e5] [cursor=pointer]'
    text, _ = compact(next_page, refs)
    assert text.splitlines() == ["- main:", '  - combobox "Room" [ref=e7]', '  - button "Next" [ref=e3]']
    assert refs.page_ref("e3") == "f1e5"


def test_a_gone_control_is_known_by_what_it_was_and_resolves_to_nothing():
    refs = RefMap()
    compact(STEP_ONE, refs)
    compact('- button "Done" [ref=e20]', refs)

    assert refs.page_ref("e1") is None
    assert refs.describe("e1") == ("radio", "Leak")
    assert refs.page_ref("e99") is None and refs.describe("e99") is None


def test_controls_with_the_same_name_keep_their_own_refs_in_page_order():
    refs = RefMap()
    page = '- button "Add" [ref=e1]\n- button "Add" [ref=e2]'
    text, _ = compact(page, refs)
    assert text.splitlines() == ['- button "Add" [ref=e1]', '- button "Add" [ref=e2]']
    compact(page.replace("e1", "e7").replace("e2", "e8"), refs)
    assert (refs.page_ref("e1"), refs.page_ref("e2")) == ("e7", "e8")


def test_a_long_page_is_cut_with_a_way_to_read_the_rest():
    raw = "\n".join(f'- link "Result {n}" [ref=e{n}]' for n in range(1, 2000))
    text, _ = compact(raw, RefMap(), max_chars=2000)

    assert len(text) < 2200
    assert text.endswith("more lines not shown: scroll, or use browser_extract for the page's text.")


def test_a_card_fields_value_never_reaches_the_model():
    raw = "\n".join([
        '- textbox "Card number" [ref=e1]: 4242 4242 4242 4242',
        '- iframe [ref=e2]:',
        '  - textbox "CVC" [ref=f1e1]: "314"',
        '  - textbox "Expiry (MM / YY)" [ref=f1e2]: 12 / 30',
        '- textbox "Name on card" [ref=e3]: Sam Doe',
        '- text: Paying with 4242424242424242',
        '- textbox "Order note" [ref=e4]: Leave at the door',
        '- text: "Order 1234567890123"',
    ])
    text, _ = compact(raw, RefMap())

    assert "4242" not in text and "314" not in text and "12 / 30" not in text and "Sam Doe" not in text
    assert '- textbox "Card number" [ref=e1]: [hidden]' in text
    assert "Leave at the door" in text and "1234567890123" in text  # not card numbers


def long_page(scrolled: int) -> str:
    """An article's 300 links, 100 px apart, read when the page is *scrolled* down that far."""

    lines = ["- document [ref=e1] [box=0,%d,1200,30000]:" % -scrolled]
    for n in range(300):
        top = n * 100 - scrolled
        lines += [f"  - paragraph [ref=e{n * 2 + 2}] [box=0,{top},1200,90]:", f"    - text: About topic {n}",
                  f'    - link "Reference {n}" [ref=e{n * 2 + 3}] [cursor=pointer] [box=10,{top},200.5,20]']
    return "\n".join(lines)


def test_a_long_page_shows_the_part_in_view_first_so_scrolling_brings_the_rest():
    refs = RefMap()
    top, _ = compact(long_page(0), refs, max_chars=2000, view=(1200, 800))
    assert "Reference 0" in top and "Reference 250" not in top and "[box=" not in top
    assert "\n…\n" not in top  # one piece from the top, as a page always read

    down, _ = compact(long_page(25_000), refs, max_chars=2000, view=(1200, 800))
    shown = [int(line.rsplit('"', 2)[1].split()[1]) for line in down.splitlines() if "Reference" in line]
    assert set(range(250, 258)) <= set(shown) and shown == sorted(shown) and min(shown) >= 250
    assert "About topic 250" in down  # the words beside a control come with it
    assert down.endswith("more lines not shown: scroll, or use browser_extract for the page's text.")
    assert len(down) < 2200
    # The same control keeps its ref wherever the page is.
    assert '"Reference 0" [ref=e1]' in top and '"Reference 250" [ref=e251]' in down
    # At the page's end the room left shows what comes before.
    end, _ = compact(long_page(29_200), refs, max_chars=2000, view=(1200, 800))
    assert "Reference 299" in end and "Reference 291" in end


def test_what_is_off_to_the_side_or_in_a_frame_below_isnt_in_view():
    filler = [f'- link "Filler {n}" [ref=e{n + 50}] [box=0,{900 + n * 30},100,20]' for n in range(200)]
    raw = "\n".join([
        '- link "Skip to content" [ref=e1] [box=-9999,0,100,20]',
        "- iframe [ref=e2] [box=0,5000,600,400]:",  # A frame's boxes start at the frame.
        '  - button "Pay in the frame" [ref=f1e2] [box=10,10,80,30]',
        *filler,
        '- button "Sticky help" [ref=e3] [box=1100,700,80,30]',
    ])
    text, _ = compact(raw, RefMap(), max_chars=1500, view=(1200, 800))
    assert 'button "Sticky help"' in text.splitlines()[-2]  # in view, though last on the page
    below, _ = compact(raw, RefMap(), max_chars=140, view=(1200, 800))
    assert "Sticky help" in below and "Pay in the frame" not in below and "Skip to content" not in below


@pytest.mark.parametrize(("role", "box"), [("dialog", "300,200,600,400"), ("region", "0,640,1200,160"),
                                           ("generic", "0,640,1200,160")])
@pytest.mark.parametrize("scrolled", [0, 15_000, 29_200])
def test_a_banner_or_dialog_over_a_full_page_keeps_its_buttons(role, box, scrolled):
    """Fixed over the page and last in it, under a header that stays at the top: more is in view than fits."""

    x, y, _width, _height = (int(part) for part in box.split(","))
    header = ["- banner [ref=h1] [box=0,0,1200,60]:",
              *(f'  - link "Menu {n}" [ref=h{n + 2}] [box={n * 100},20,80,20]' for n in range(8))]
    page = ["- main [ref=m1] [box=0,%d,1200,30000]:" % -scrolled,
            *(f'  - link "Story {n} with a headline of some length" [ref=m{n + 2}] '
              f'[box={(n % 10) * 120},{n // 10 * 20 - scrolled},110,18]' for n in range(15_000))]
    over = [f"- {role} [ref=b1] [box={box}]:", f"  - paragraph [ref=b2] [box={x + 20},{y + 20},500,40]: We use cookies",
            f'  - button "Accept all" [ref=b3] [box={x + 20},{y + 80},100,30]',
            f'  - button "Reject all" [ref=b4] [box={x + 140},{y + 80},100,30]']
    text, _ = compact("\n".join([*header, *page, *over]), RefMap(), max_chars=3000, view=(1200, 800))
    lines = text.splitlines()
    assert 'button "Accept all"' in lines[-3] and 'button "Reject all"' in lines[-2] and "cookies" in lines[-4]
    assert "Menu 0" in text  # the header, and then the page where it is scrolled to
    stories = [int(line.split("Story ")[1].split()[0]) for line in lines if "Story" in line]
    assert stories and min(stories) >= min(scrolled, 29_200) // 20 * 10


def test_what_follows_the_page_fills_the_room_left_under_a_header_that_stays():
    header = '- link "Menu" [ref=e1] [box=0,20,80,20]'
    page = [f'- link "Story {n}" [ref=e{n + 2}] [box=0,{n * 100 - 5000},110,18]' for n in range(100)]
    text, _ = compact("\n".join([header, *page]), RefMap(), max_chars=900, view=(1200, 800))
    assert '"Menu"' in text and '"Story 50"' in text and '"Story 65"' in text
    assert '"Story 0"' not in text and '"Story 49"' not in text
