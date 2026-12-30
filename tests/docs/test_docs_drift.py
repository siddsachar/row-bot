"""The docs drift checks (scripts/docs/drift): each finds what a page gets wrong about the app, and passes
what it gets right. The app's names come from the code itself, so these hold as the app changes."""

from __future__ import annotations

import pytest

from scripts.docs.drift import (
    capture_targets,
    cli_commands,
    env_vars,
    metadata_routes,
    run,
    settings_paths,
    ui_labels,
    version_words,
)
from scripts.docs.drift.common import Finding, literal_in

INVENTED = "Zorblax quintuple"


def _labels() -> dict[str, str]:
    return {leaf: label for label, leaf in ((label, leaf) for label, leaf in settings_paths.model()[0].items())}


def _display(leaf: str) -> str:
    return settings_paths._display(leaf)


def test_a_settings_path_to_a_page_the_app_has_passes_and_one_it_does_not_have_is_flagged() -> None:
    leaf = next(iter(_labels()))

    assert settings_paths.check_line(f"Open **Settings › {_display(leaf)}** to change it.") == []
    assert settings_paths.check_line(f"Open Settings › {INVENTED}.") == [
        (f"Settings › {INVENTED}", "no Settings page has this name")
    ]
    assert settings_paths.check_line(f"Open Settings -> {_display(leaf)}.") == [
        (f"Settings -> {_display(leaf)}", "write the path with ›")
    ]
    # A path written with an arrow is still checked.
    assert settings_paths.check_line(f"Open Settings -> {INVENTED}.") == [
        (f"Settings -> {INVENTED}", "write the path with ›"),
        (f"Settings › {INVENTED}", "no Settings page has this name"),
    ]


def test_a_section_written_under_the_wrong_page_is_flagged_with_the_page_that_shows_it() -> None:
    _leaves, rows = settings_paths.model()
    texts = settings_paths.page_text()
    for row in settings_paths._settings()["rows"]:
        home, label = row["leaf"], row["label"]
        others = [
            leaf for leaf in texts
            if leaf != home and leaf not in settings_paths.DATA_PAGES
            and label.lower() not in rows.get(leaf, set()) and not literal_in(texts[leaf], label)
        ]
        if others and sum(label.lower() in labels for labels in rows.values()) == 1:
            break
    else:
        pytest.fail("no row label is shown on one Settings page only")

    assert settings_paths.check_line(f"Settings › {_display(home)} › {label}") == []
    ((written, why),) = settings_paths.check_line(f"Settings › {_display(others[0])} › {label}")
    assert written.startswith(f"Settings › {_display(others[0])} › ")
    assert why == f"the app shows it on Settings › {_display(home)}"


def test_a_group_may_name_its_page_before_the_page() -> None:
    for group, leaf in settings_paths._settings()["leaves"]:
        group_leaves = [other for grp, other in settings_paths._settings()["leaves"] if grp["id"] == group["id"]]
        if group["label"] in map(_display, group_leaves) and _display(leaf) != group["label"]:
            assert settings_paths.check_line(f"Settings › {group['label']} › {_display(leaf)}") == []
            return
    pytest.skip("no Settings group shares its name with one of its pages")


def test_the_labels_a_how_to_tells_you_to_use_are_the_bold_words_after_an_instruction_and_bold_paths() -> None:
    text = "Choose **Alpha** and read **Beta**. Then open **Home › Gamma**, or turn on the **Delta**."

    assert [label for _offset, label in ui_labels.labels_in(text)] == ["Alpha", "Home › Gamma", "Delta"]


def test_bold_words_a_page_says_a_control_does_something_with_are_labels_but_lead_ins_are_not() -> None:
    text = (
        "**Add it in Gamma** on this page goes there. **Open the Delta** opens it. **A Zorblax card** shows its"
        " name. **Safer by default.** Nothing goes there. **Epsilon** link."
    )

    assert [label for _offset, label in ui_labels.labels_in(text)] == ["Add it in Gamma", "Open the Delta"]


def test_a_drawn_back_arrow_or_an_added_question_mark_is_not_part_of_the_label() -> None:
    shown = settings_paths._settings()["rows"][0]["label"]

    assert ui_labels.missing(f"‹ {shown}") == []
    assert ui_labels.missing(f"{shown}?") == []
    assert ui_labels.missing(f"‹ {INVENTED}?") == [f"‹ {INVENTED}?"]

def test_a_label_the_app_does_not_show_is_flagged_and_one_it_shows_passes() -> None:
    shown = settings_paths._settings()["rows"][0]["label"]

    assert ui_labels.missing(INVENTED) == [INVENTED]
    assert ui_labels.missing(shown) == []
    assert ui_labels.missing(f"⋯ › {shown}") == []  # the ⋯ menu is an icon
    assert ui_labels.missing(f"⋯ › {INVENTED}") == [INVENTED]
    assert ui_labels.missing(f"Settings › {INVENTED}") == []  # Settings paths are the settings check's
    assert ui_labels.missing(f'"{INVENTED}"') == []  # a quoted message isn't a control


def test_a_capture_route_the_client_does_not_serve_is_flagged() -> None:
    leaf = next(iter(_labels()))

    assert capture_targets.route_problem(f"/app-v2/settings/{leaf}") == ""
    assert capture_targets.route_problem("/app-v2/settings/zorblax") == "no Settings page has the id zorblax"
    assert capture_targets.route_problem("/app-v2/?tab=zorblax") == "Home has no tab zorblax"
    assert capture_targets.route_problem("/app-v2/zorblax/quintuple/page") == "no route serves /zorblax/quintuple/page"


def test_a_capture_text_that_is_not_in_the_app_or_the_demo_data_is_flagged() -> None:
    leaf = next(iter(_labels()))
    shown = settings_paths._settings()["rows"][0]["label"]
    manifest = {"screenshots": {
        "fine": {"route": f"/app-v2/settings/{leaf}", "expected_text": [shown]},
        "stale": {"route": "/app-v2/", "expected_text": [INVENTED], "actions": [{"click_text": INVENTED}],
                  "capture_selector": f'[aria-label="{INVENTED}"]'},
    }}

    found = capture_targets.check(manifest)

    assert {finding.text for finding in found} == {f"stale: {INVENTED}"}
    assert len(found) == 3


def test_an_environment_variable_the_code_does_not_read_is_flagged() -> None:
    invented = "ROW_BOT_" + "ZORBLAX_QUINTUPLE"  # built here, so that this file doesn't name it

    assert env_vars.problem("ROW_BOT_DATA_DIR") == ""
    assert env_vars.problem(invented) == "the code doesn't read it"
    # A name the code builds from a prefix, and a family of them.
    assert env_vars.problem("ROW_BOT_RUN_MODEL") == ""
    assert env_vars.problem("ROW_BOT_RUN_") == ""
    assert env_vars.problem(invented[:-len("QUINTUPLE")]) == "the code reads no variable starting with it"


def test_a_command_or_option_the_cli_does_not_have_is_flagged() -> None:
    assert cli_commands.problems("row-bot access invite --layout desktop") == []
    assert cli_commands.problems("row-bot invite") == ["row-bot invite"]  # it is `row-bot access invite`
    assert cli_commands.problems("row-bot zorblax") == ["row-bot zorblax"]
    assert cli_commands.problems("row-bot access invite --zorblax") == ["--zorblax"]


def test_the_commands_are_found_in_a_pages_code_including_after_docker_exec() -> None:
    page = (
        "Run `row-bot serve --port 8090`, not row-bot in prose.\n\n"
        "```bash\ndocker exec -it row-bot row-bot access list\ndocker run --name row-bot --restart unless-stopped img\n```\n"
    )

    assert [command for _offset, command in cli_commands._commands(page)] == [
        "row-bot access list",
        "row-bot serve --port 8090",
    ]


def test_a_metadata_route_to_a_missing_page_or_an_unlisted_stub_is_flagged() -> None:
    pages = metadata_routes.docs_pages()
    listed = next(route for route, shown in pages.items() if shown and route != "/docs")
    stub = next((route for route, shown in pages.items() if not shown), None)

    assert metadata_routes.route_problem(f"{listed}#a-section") == ""
    assert metadata_routes.route_problem("/docs/zorblax") == "no docs page has this route"
    assert metadata_routes.route_problem("/app-v2/settings") == ""  # not a docs route
    if stub:
        assert metadata_routes.route_problem(stub) == "an unlisted stub, not the page"


def test_version_words_that_disagree_with_the_release_are_flagged(monkeypatch) -> None:
    news = version_words.whats_new_version()
    monkeypatch.setattr(version_words, "released", lambda: "99.0.0")

    texts = {finding.text for finding in version_words.check()}

    assert f"What's new in {news}" in texts  # What's New is older than the release
    assert any(text.startswith("These pages describe Row-Bot") for text in texts)


def test_a_run_fails_on_a_new_finding_and_on_a_known_entry_that_was_fixed() -> None:
    found = [Finding("ui-labels", "a.mdx", 3, "Old button"), Finding("ui-labels", "b.mdx", 7, "Their button")]
    ledger = {
        "allowed": [{"check": "ui-labels", "text": "Their button", "why": "another product"}],
        "known": [{"check": "ui-labels", "page": "a.mdx", "text": "Old button"}],
    }

    assert run.judge(found, ledger) == ([], [])
    # A new finding fails; so does a known one that is gone (its line must go too).
    new, stale = run.judge(found[1:] + [Finding("cli", "c.mdx", 1, "row-bot zorblax")], ledger)
    assert [finding.text for finding in new] == ["row-bot zorblax"]
    assert stale == ["known: ui-labels | a.mdx | Old button"]
    # An allowed entry names its page when it has one.
    assert run.judge([Finding("ui-labels", "z.mdx", 1, "Old button")], ledger)[0]


def test_the_known_list_is_one_entry_a_line_and_reads_back() -> None:
    import yaml

    found = [Finding("settings-paths", "a.mdx", 1, "Settings › Old: name"), Finding("settings-paths", "a.mdx", 9, "Settings › Old: name")]

    text = run.known_list(found)

    assert text.count("\n  - {") == 1
    assert yaml.safe_load(text) == {"known": [{"check": "settings-paths", "page": "a.mdx", "text": "Settings › Old: name"}]}
