"""What a goal asks for is not sent back to the coding agent as a generated look. A run repairs such looks unless told otherwise."""

import pytest

from contexer.look.goal import asks_for


@pytest.mark.parametrize(
    "goal",
    [
        "Add a section that shows our three features, each with an icon",
        "Show the main features on the start page",
        "List our 3 services with a short text for each",
        "Add a why-us part with four reasons to book",
        "Explain how it works in three steps",
        "Add six short benefits under the headline",
    ],
)
def test_a_goal_that_names_several_things_asks_for_a_row_of_them(goal: str) -> None:
    assert asks_for(goal, "feature-cards")


@pytest.mark.parametrize("goal", ["Show our services, each with an icon", "Put icons next to the headings", "Add a contact block with icons for phone and mail"])
def test_a_goal_that_names_icons_asks_for_their_tiles(goal: str) -> None:
    assert asks_for(goal, "icon-tiles")


@pytest.mark.parametrize(
    ("goal", "rule"),
    [
        ("Add a feature to export notes", "feature-cards"),
        ("Make a landing page for my bakery", "feature-cards"),
        ("Add a delete icon to each note", "icon-tiles"),
        ("Add the features flag to the config", "feature-cards"),
        ("Add a search box", "icon-tiles"),
        ("Show the services page without icons", "icon-tiles"),
        ("Show our three features, each with an icon", "purple-gradient"),
    ],
)
def test_what_a_goal_does_not_name_is_not_asked_for(goal: str, rule: str) -> None:
    assert not asks_for(goal, rule)
