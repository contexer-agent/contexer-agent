"""Whether a check says that the rows it does not touch stay as they are (#404).

What hangs on it: a value of such a row that the page does not have may be put right in the draft, and a run may ask a person
instead of having the app repaired. Read where it is not said, it lets an app pass that leaves the other rows alone though the
goal changes them. So only whole statements count, about what the list holds, and what is not recognised is only flagged.
"""

from __future__ import annotations

import pytest

from contexer.contract.stays import others_change, rest_stays

LOANS = {"student", "loan", "saved"}

SAYS_SO = [
    "Saving valid edits updates only the selected saved loan and leaves the other saved loans unchanged.",
    "Saving an edited loan updates only that loan and keeps the new values after reloading.",
    "Saving an edited loan changes only that loan and keeps the other saved loan unchanged.",
    "Saving edits updates only the selected loan row in Saved loans and leaves other saved loans unchanged.",
    "Only the edited loan changes",
    "Save updates that loan only",
    "The other loan stays as it is",
    "The other loans stay the same",
    "All other loans stay as they are.",
    "Every other loan is untouched",
    "The remaining loans are unchanged",
    "Other loans are not modified",
    "The other loans are not changed",
    "The other loan isn't touched",
    "The other loan isn’t touched",
    "Editing one loan leaves the rest as they were",
    "Editing one loan does not affect the others",
    "The edit doesn't affect other rows",
    "Editing a loan updates that row in place without touching the others",
    "Checks that the other loans on the page stay unchanged after Save",
    "Editing the next loan leaves the others unchanged",
    "The edited loan shows the new values, while the other loan stays the same",
    "Starting a task changes nothing else",
    "Nothing else on the page changes",
    "No other loan is changed",
    "Save changes no other loan",
    "Cancel closes the form and changes nothing",
    "Nothing is saved when Cancel is pressed",
    "A loan amount of 0 is not saved and shows the message",
    "A negative amount cannot be saved",
    "An empty amount isn't saved",
]

SAYS_SOMETHING_ELSE = [
    "",
    "Save updates the loan",
    "Every share is worked out again",
    '"Refinance" sets the interest of all other loans to 5%',
    "What was left moves to the next loan",
    "Only the share of the other loans is worked out again",
    # "Nothing", "only the" and "no other" of something else, and a value that goes on to another row.
    "Nothing is owed on the car loan once it is paid off, and its payment goes to the student loan",
    "Paying off the car loan raises only the payment of the student loan",
    "Paying off a loan changes no other rate and moves its payment to the next loan",
    "Without saving anything else, the payment moves on to the next loan",
    "Only the next loan changes",
    "The balance is unchanged and the payment is added to the loan below",
    "Another loan gets the payment and keeps it after a reload",
    "The new rate is kept after a reload, and the other loans get it too",
    "Refinancing one gives the other loans the same rate",
    # It says that something stays, or that others are there, and not that the others stay.
    "The other loans keep their balance and get the new interest",
    "Refinancing one loan sets the interest of every loan, and the balances are not changed",
    "The new interest is kept for the other loans too",
    "Raising one weight lowers the others so that the sum stays 100%",
    "Setting a default rate changes the other loans, which stay sorted by name",
    "The names of the other loans stay the same",
    "The other loans' names stay the same and their rates drop",
    "The other loan stays at 0% after a reload",
    "The rate of the other loans is 0% and remains so after a reload",
    "The other loans get the new rate and it stays after a reload",
    "The rest of the payment stays unchanged",
    "The remaining balance stays the same",
    "Deleting a loan leaves the other loans with new shares",
    "Pressing Reset keeps the names of the other loans and sets their rates to 0%",
    "The others are updated to the same rate and remain in the list",
    "Deleting one keeps the others",
    # It says the opposite.
    "No other loan stays at the old interest",
    "No other loan stays unchanged",
    "The other loans do not keep their old interest",
    "The other loans don't stay unchanged",
    "The other loans no longer stay as they were",
    "Saving does not leave the other loans unchanged",
    "Instead of leaving the other loans unchanged, Save sets them to 0%",
    "The other loans stay unchanged until Apply is pressed",
    "Unless the other loans are changed too, saving is refused",
    "No other loan needs to be edited for the new rate",
    "Nothing changes until Save is pressed, then every loan has the new rate",
    "The new rate is not saved until Apply is pressed; then all loans show it",
    "An amount of 0 is not saved, and the rate of the other loans drops to 0%",
    # "Only this" of something the list does not hold.
    "Pressing 'Set rate' updates only this group's loans",
    "Refinancing updates only the selected group of loans",
    "Refinancing updates only the selected group",
    "Editing only this field changes the rate of every loan",
    "Changing only the selected currency converts all balances",
    "Paying off the car loan updates this student loan's rate only",
    # "Not saved" as a word on the page, and "not" of something else.
    "The draft is saved and the message 'not saved' is gone",
    "Unsaved changes are marked as not saved",
    "The page does not say that anything was not saved",
    "The interest is not changed for the car loan but is set to 0% for the student loan",
    "The discount is not applied twice",
    "The other loans get cheaper when one is paid; nothing is updated by hand",
    # Said with an exception, or of more than one row.
    "Nothing else changes except the rate of the student loan",
    "The other loan stays unchanged except for its rate",
    "The other loans stay the same but show the new rate",
    "The other loans are unchanged in name and take the new rate",
    "Refinancing changes nothing in the list but the rate of the student loan",
    "Editing the bank updates only the selected loan and the loans of the same bank",
    "Editing the bank updates only that loan, and all loans of the bank",
]


@pytest.mark.parametrize("description", SAYS_SO)
def test_a_check_that_says_the_others_stay_is_understood(description: str) -> None:
    assert rest_stays(description, LOANS)


@pytest.mark.parametrize("description", SAYS_SOMETHING_ELSE)
def test_a_check_that_says_anything_else_is_not(description: str) -> None:
    assert not rest_stays(description, LOANS)


def test_only_what_the_list_holds_is_meant() -> None:
    assert rest_stays("Saving updates only the edited task", {"tasks", "buy", "milk"})
    assert not rest_stays("Saving updates only the edited task", LOANS)
    assert rest_stays("Saving updates only the edited task")  # before the page was read, what its lists hold is not known


def test_a_check_that_says_that_very_row_changes_does_not_say_that_it_stays() -> None:
    for said in ("Only the edited loan is updated, then the student loan is set to 0%", "Saving updates only that loan and sets the interest of the student loan to 5%"):
        assert rest_stays(said, LOANS) and not rest_stays(said, LOANS, "Student loan")
    for said in ("Saving changes the car loan and leaves the student loan as it was", "Save works, and the Student loan stays unchanged", "The student loan is not changed"):
        assert rest_stays(said, LOANS, "Student loan") and rest_stays(said) and not rest_stays(said, LOANS, "Boat loan")
    for said in ("The student loan does not stay unchanged", "The rate of the student loan stays the same", "The student loan is not changed but for its rate"):
        assert not rest_stays(said, LOANS, "Student loan")


@pytest.mark.parametrize(
    ("goal", "change"),
    [
        ('"Refinance" on a loan sets the interest of all loans to 3%.', True),
        ("Raising one weight lowers the others so that the sum is 100%.", True),
        ("When a loan is paid off, every other loan gets a part of its payment.", True),
        ("Saving a rate updates each loan of that bank.", True),
        ('Each saved loan has an "Edit" button that opens its values in a form. Save updates that loan only.', False),
        ("Editing changes only that loan and leaves all other loans as they are.", False),
        ("Saving updates the loan, not the others.", False),
        ("Saving updates the loan. All loans are listed by name.", False),
    ],
)
def test_a_goal_that_changes_other_rows_is_told(goal: str, change: bool) -> None:
    assert others_change(goal) is change
