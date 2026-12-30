"""Auto-recall shows what the latest request is about, and little else.

Measured on a real profile (12 Nov 2026): every turn got five memories, mostly the same project records,
because a keyword hit was also counted as the meaning score, three messages were matched at once, and
recency and tier carried a third of the bar. These tests pin the behaviour that replaced it.
"""

from __future__ import annotations

import pytest


def _modules(tmp_path, monkeypatch, reload_for_data_dir):
    (kg,) = reload_for_data_dir(tmp_path / "data", "row_bot.knowledge_graph")
    (policy,) = reload_for_data_dir(tmp_path / "data", "row_bot.memory_policy")
    kg._skip_reindex = True
    return kg, policy


def _meaning(kg, monkeypatch, scores: dict[str, float], *, mean: float = 0.45):
    """Matching by meaning, faked: these memories at these similarities; every other memory at ``mean``."""
    def semantic_search(query, top_k=5, threshold=0.5, *, for_auto_recall=False, stats=None, accept=None, calibrated_min=0.0):
        if stats is not None:
            stats["mean"] = mean
        hits = []
        for entity_id, score in sorted(scores.items(), key=lambda item: -item[1]):
            if score >= threshold:
                entity = kg.get_entity(entity_id)
                entity["score"] = score
                hits.append(entity)
        return list(filter(accept, hits))[:top_k]

    monkeypatch.setattr(kg, "semantic_search", semantic_search)


def _recall(policy, latest: str, recent: list[str] | None = None):
    return policy.build_auto_recall(latest, recent or [], runtime_surface="agent", context_window=200_000)


def test_a_memory_found_by_meaning_and_by_its_name_keeps_its_meaning_score(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    theme = kg.save_entity("preference", "App recordings theme", "Recordings of the app are made in dark theme.")
    _meaning(kg, monkeypatch, {theme["id"]: 0.77}, mean=0.37)

    decision = _recall(policy, "use dark theme for app recordings")

    assert [m["id"] for m in decision.selected] == [theme["id"]]
    shown = decision.selected[0]["policy_debug"]
    assert shown["semantic"] > 0.5 and shown["lexical"] > 0


def test_a_name_in_the_message_alone_does_not_bring_its_record_in(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    kg.save_entity("project", "Atlas", "A long record of everything about the Atlas project.")
    kg.save_entity("organisation", "X", "The social network the user posts on.")
    _meaning(kg, monkeypatch, {})

    decision = _recall(policy, "Atlas: post the morning thread on X at ten and the evening one at four")

    assert decision.allowed is False
    assert decision.reason == "no_valid_candidates"
    assert decision.selected == []


def test_a_specific_name_still_finds_its_memory_when_meaning_misses_it(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    trends = kg.save_entity("project", "Trends workflow", "Daily research run; its credits ran out on Monday.")
    _meaning(kg, monkeypatch, {})

    decision = _recall(policy, "we need to uplift the trends workflow, it failed again")

    assert [m["id"] for m in decision.selected] == [trends["id"]]


def test_without_meaning_search_words_alone_decide(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    code = kg.save_entity("fact", "Rosebud", "The user's code word.")

    def unavailable(*args, **kwargs):
        raise kg.MemorySemanticUnavailable("local_model_missing", "The search model isn't downloaded.")

    monkeypatch.setattr(kg, "semantic_search", unavailable)
    monkeypatch.setattr(policy, "_publish_fallback_notice", lambda **kwargs: {})

    decision = _recall(policy, "what is my rosebud")

    assert [m["id"] for m in decision.selected] == [code["id"]]


def test_a_meaning_score_near_the_query_average_is_not_relevance(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    japan = kg.save_entity("project", "Japan trip", "Planning a two-week trip around northern Japan.")
    context = kg.save_entity("concept", "Context window", "How many tokens a model reads at once.")
    # Both clear the bar on raw similarity; only one stands above what every memory scores for this query.
    _meaning(kg, monkeypatch, {japan["id"]: 0.68, context["id"]: 0.52}, mean=0.46)

    decision = _recall(policy, "compare Sapporo, Fukuoka and Sendai for a winter visit")

    assert [m["id"] for m in decision.selected] == [japan["id"]]
    assert any(r["id"] == context["id"] for r in decision.trace["rejected"])


def test_memories_far_below_the_best_one_are_left_out(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    exact = kg.save_entity("preference", "Video captions", "No captions on launch films; narration only.")
    loose = [kg.save_entity("project", f"Old film {n}", f"An earlier film, number {n}.") for n in range(4)]
    _meaning(kg, monkeypatch, {exact["id"]: 0.90, **{e["id"]: 0.68 for e in loose}}, mean=0.40)

    decision = _recall(policy, "why do you keep writing captions on the launch film")

    assert [m["id"] for m in decision.selected] == [exact["id"]]


def test_earlier_messages_are_read_only_for_a_short_follow_up(tmp_path, monkeypatch, reload_for_data_dir):
    _kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    earlier = "render the launch film again with the new music track"

    assert policy._build_query("make the bicycle in the picture blue please", [earlier]) == (
        "make the bicycle in the picture blue please"
    )
    assert earlier in policy._build_query("try now", [earlier, "something older"])
    assert "something older" not in policy._build_query("try now", [earlier, "something older"])


def test_a_task_that_names_a_tool_still_gets_memory(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    skill = kg.save_entity("project", "Promotional video skill", "How the owner's launch films are styled.")
    _meaning(kg, monkeypatch, {skill["id"]: 0.85}, mean=0.40)

    task = _recall(policy, "update the promotional video skill with the steps you used for this final version")
    status = _recall(policy, "what model are you using?")

    assert [m["id"] for m in task.selected] == [skill["id"]]
    assert status.reason == "runtime_status_request"


def test_two_records_with_one_name_are_shown_once(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    first = kg.save_entity("project", "Launch film", "The 5.3.3 launch film, full screen.")
    second = kg.save_entity("project", "launch film", "Older notes on the launch film.")
    _meaning(kg, monkeypatch, {first["id"]: 0.78, second["id"]: 0.72}, mean=0.40)

    decision = _recall(policy, "how is the launch film coming along")

    assert [m["id"] for m in decision.selected] == [first["id"]]


def test_a_learning_lesson_is_recalled_on_the_turn_it_applies_to(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    lesson = kg.save_entity(
        "self_knowledge",
        "Video: verify narration against its transcript",
        "Before delivering a narrated video, read its transcript and check every scene is voiced.",
        source="learning",
        properties={"learning_change": "change-1"},
    )
    garden = kg.save_entity("project", "Garden beds", "Raised beds planned for the spring.")
    # A lesson is found by meaning like any memory: a lesson in use stays in the turns it applies to.
    _meaning(kg, monkeypatch, {lesson["id"]: 0.72, garden["id"]: 0.47}, mean=0.42)

    decision = _recall(policy, "render the narrated launch video and check the voice-over before sending it")

    assert [m["id"] for m in decision.selected] == [lesson["id"]]


def test_a_request_for_a_suggestion_brings_in_the_persons_own_taste(tmp_path, monkeypatch, reload_for_data_dir):
    """LongMemEval-S (27 Nov): a saved preference sat just under the bar, so "suggest …" got a generic answer."""
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    podcasts = kg.save_entity("preference", "Podcast taste", "Likes true crime; wants to try history and science.")
    _meaning(kg, monkeypatch, {podcasts["id"]: 0.56}, mean=0.40)

    plain = _recall(policy, "something to listen to on the drive to work this week")
    asked = _recall(policy, "can you suggest something to listen to on the drive to work this week")

    assert plain.selected == [] and any(r["reason"] == "below_threshold" for r in plain.trace["rejected"])
    assert [m["id"] for m in asked.selected] == [podcasts["id"]]




@pytest.mark.parametrize("request_words", [
    "Find me the cheapest flight from London to Edinburgh next Friday morning",
    "Book me a flight from London to Edinburgh next Friday morning",
    "Look for flights from London to Edinburgh next Friday morning",
    "Plan me a weekend trip to Edinburgh",
    "Could you plan us two days in Edinburgh?",
    "Help us plan a trip to Edinburgh",
    "How do we get to Edinburgh by Friday morning?",
])
def test_a_standing_preference_reaches_a_request_to_find_or_book(tmp_path, monkeypatch, reload_for_data_dir,
                                                                 request_words):
    """F6 / R10: "I only travel by train" scored 0.41 against "the cheapest flight to Edinburgh" (12 Dec), and 0.26 on
    a new profile (22 Dec), under the bar, so the flight was searched as if it weren't saved. A plan, booking or purchase
    brings the best two preferences retrieved for it in, whatever their score; other memories keep their bar."""
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    train = kg.save_entity("preference", "Travel preference", "Only travels by train; doesn't fly.")
    seat = kg.save_entity("preference", "Seat preference", "Likes a window seat facing forwards.")
    coffee = kg.save_entity("preference", "Coffee order", "Oat flat white, no sugar.")
    office = kg.save_entity("fact", "Edinburgh office", "The Edinburgh office opens at nine on Fridays.")
    _meaning(kg, monkeypatch, {train["id"]: 0.50, seat["id"]: 0.46, coffee["id"]: 0.42, office["id"]: 0.50},
             mean=0.40)

    plain = _recall(policy, "Flights from London to Edinburgh next Friday morning")
    planned = _recall(policy, request_words)

    assert plain.selected == [] and any(r["reason"] == "below_threshold" for r in plain.trace["rejected"])
    assert [m["id"] for m in planned.selected] == [train["id"], seat["id"]], "the best two preferences, no fact"
    assert planned.trace["plan_request"] is True


@pytest.mark.parametrize("request_words", [
    "Help me plan next Friday in Edinburgh",
    "How should I get to Edinburgh on Saturday?",
    "What's the best way to get from London to Edinburgh?",
])
def test_a_plan_that_also_asks_for_advice_brings_the_preference_along(tmp_path, monkeypatch, reload_for_data_dir,
                                                                      request_words):
    """U109: these ask for ideas too, whose bar is lower but still above this preference."""
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    train = kg.save_entity("preference", "Travel preference", "Only travels by train; doesn't fly.")
    office = kg.save_entity("fact", "Edinburgh office", "The Edinburgh office opens at nine on Fridays.")
    _meaning(kg, monkeypatch, {train["id"]: 0.44, office["id"]: 0.44}, mean=0.40)

    planned = _recall(policy, request_words)

    assert [m["id"] for m in planned.selected] == [train["id"]]
    assert planned.trace["open_request"] is True and planned.trace["plan_request"] is True


@pytest.mark.parametrize("words", [
    "The plan me and Tom made for Edinburgh didn't work out",
    "Did you see the plan us two wrote for Edinburgh?",
    "How do I get to the settings page?",
    "How can I get to the Friday report's folder",
    "Edinburgh is how we got there last year",
])
def test_words_that_only_look_like_a_plan_bring_no_preference_along(tmp_path, monkeypatch, reload_for_data_dir, words):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    train = kg.save_entity("preference", "Travel preference", "Only travels by train; doesn't fly.")
    _meaning(kg, monkeypatch, {train["id"]: 0.50}, mean=0.40)

    recalled = _recall(policy, words)

    assert recalled.selected == [] and not recalled.trace.get("plan_request")


def test_a_plan_that_asks_for_ideas_keeps_every_preference_that_fits_it(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    fits = [kg.save_entity("preference", f"Trip note {n}", f"Something the person likes on trips, number {n}.")
            for n in range(4)]
    train = kg.save_entity("preference", "Travel preference", "Only travels by train; doesn't fly.")
    _meaning(kg, monkeypatch, {**{e["id"]: 0.80 for e in fits}, train["id"]: 0.50}, mean=0.40)

    asked = _recall(policy, "Help me plan a weekend by the coast")

    assert {m["id"] for m in asked.selected} == {train["id"], *(e["id"] for e in fits)}


def test_a_word_like_suggested_in_a_correction_is_not_a_request(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    podcasts = kg.save_entity("preference", "Podcast taste", "Likes true crime; wants to try history and science.")
    _meaning(kg, monkeypatch, {podcasts["id"]: 0.56}, mean=0.40)

    corrected = _recall(policy, "the suggested time for something to listen to on the drive to work was wrong")

    assert corrected.selected == [] and corrected.trace.get("open_request") is not True

def test_a_request_for_a_suggestion_shows_a_few_more_memories(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    notes = [kg.save_entity("preference", f"Trip note {n}", f"Something the person likes on trips, number {n}.")
             for n in range(10)]
    _meaning(kg, monkeypatch, {e["id"]: 0.80 for e in notes}, mean=0.40)

    plain = _recall(policy, "the weekend trip to the coast with my sister")
    asked = _recall(policy, "any ideas for the weekend trip to the coast with my sister")

    assert len(plain.selected) == policy.AUTO_RECALL_MAX_MEMORIES
    assert len(asked.selected) == policy.AUTO_RECALL_OPEN_MAX_MEMORIES


def test_a_long_request_still_retrieves_memories(tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    preference = kg.save_entity("preference", "Garden paths", "The owner prefers gravel garden paths.")
    seen = []
    _meaning(kg, monkeypatch, {preference["id"]: 0.9}, mean=0.4)
    original = kg.retrieve_memory_candidates

    def retrieve(query, **kwargs):
        seen.append(query)
        return original(query, **kwargs)

    monkeypatch.setattr(kg, "retrieve_memory_candidates", retrieve)
    decision = _recall(policy, "Plan my garden paths. " + "Detailed requirements. " * 150)

    assert [m["id"] for m in decision.selected] == [preference["id"]]
    assert seen and 0 < len(seen[0]) <= policy.AUTO_RECALL_MAX_QUERY_CHARS


def test_a_short_follow_up_keeps_context_from_a_long_previous_request(tmp_path, monkeypatch, reload_for_data_dir):
    _kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    query = _recall(policy, "try now", ["The garden paths need gravel. " * 150]).query

    assert query.startswith("try now The garden paths need gravel.")
    assert len(query) <= policy.AUTO_RECALL_MAX_QUERY_CHARS


@pytest.mark.parametrize("length", [1_999, 2_000, 2_001, 8_000])
def test_recall_query_stays_within_the_character_limit(tmp_path, monkeypatch, reload_for_data_dir, length):
    _kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    message = ("Garden paths need gravel. " * 400)[:length].strip()

    query = _recall(policy, message).query

    if length <= policy.AUTO_RECALL_MAX_QUERY_CHARS:
        assert query == message
    else:
        assert len(query) == policy.AUTO_RECALL_MAX_QUERY_CHARS
        assert query.startswith(message[:900]) and query.endswith(message[-900:])


def test_a_question_at_the_end_of_a_long_paste_reaches_the_memory_search(
        tmp_path, monkeypatch, reload_for_data_dir):
    kg, policy = _modules(tmp_path, monkeypatch, reload_for_data_dir)
    manager = kg.save_entity("person", "Dana", "The user's manager; prefers three-line summaries.")
    seen = []
    _meaning(kg, monkeypatch, {manager["id"]: 0.9}, mean=0.4)
    original = kg.retrieve_memory_candidates

    def retrieve(query, **kwargs):
        seen.append(query)
        return original(query, **kwargs)

    monkeypatch.setattr(kg, "retrieve_memory_candidates", retrieve)
    paste = "Quarterly logistics report. " + "Shipment volumes held steady across regions. " * 120
    decision = _recall(policy, paste + "\n\nSummarise this for Dana, my manager.")

    assert seen and seen[0].startswith("Quarterly logistics report.")
    assert seen[0].endswith("Summarise this for Dana, my manager.")
    assert [m["id"] for m in decision.selected] == [manager["id"]]
