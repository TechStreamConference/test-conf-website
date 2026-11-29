import pytest

from backend.workflows import RevisionState
from backend.workflows import Workflow

_DRAFT = RevisionState.DRAFT
_PENDING = RevisionState.PENDING
_APPROVED = RevisionState.APPROVED
_REJECTED = RevisionState.REJECTED
_PUBLISHED = RevisionState.PUBLISHED
_REMOVED = RevisionState.REMOVED


@pytest.mark.parametrize(
    ("workflow", "states", "public_states"),
    [
        (Workflow.DRAFT_AND_PUBLISH, {_DRAFT, _PUBLISHED, _REMOVED}, {_PUBLISHED}),
        (Workflow.REVIEW_AND_APPROVE, {_DRAFT, _PENDING, _APPROVED, _REJECTED, _REMOVED}, {_APPROVED}),
        (Workflow.AUTO_PUBLISH, {_PUBLISHED, _REMOVED}, {_PUBLISHED}),
    ],
)
def test_workflow_has_its_states_and_public_states(
    workflow: Workflow,
    states: set[RevisionState],
    public_states: set[RevisionState],
) -> None:
    assert workflow.states == states
    assert workflow.public_states == public_states


@pytest.mark.parametrize(
    ("workflow", "initial_states"),
    [
        (Workflow.DRAFT_AND_PUBLISH, {_DRAFT, _PUBLISHED}),
        (Workflow.REVIEW_AND_APPROVE, {_DRAFT, _PENDING, _APPROVED}),
        (Workflow.AUTO_PUBLISH, {_PUBLISHED}),
    ],
)
def test_first_revision_may_only_have_an_initial_state(
    workflow: Workflow,
    initial_states: set[RevisionState],
) -> None:
    for state in RevisionState:
        assert workflow.allows(None, state) == (state in initial_states)


@pytest.mark.parametrize(
    ("workflow", "from_state", "to_state", "allowed"),
    [
        (Workflow.DRAFT_AND_PUBLISH, _DRAFT, _DRAFT, True),
        (Workflow.DRAFT_AND_PUBLISH, _PUBLISHED, _DRAFT, True),
        (Workflow.DRAFT_AND_PUBLISH, _REMOVED, _PUBLISHED, True),
        (Workflow.DRAFT_AND_PUBLISH, _REMOVED, _REMOVED, False),
        (Workflow.DRAFT_AND_PUBLISH, _DRAFT, _APPROVED, False),
        (Workflow.REVIEW_AND_APPROVE, _PENDING, _REJECTED, True),
        (Workflow.REVIEW_AND_APPROVE, _DRAFT, _REJECTED, False),
        (Workflow.REVIEW_AND_APPROVE, _APPROVED, _REJECTED, False),
        (Workflow.REVIEW_AND_APPROVE, _REJECTED, _REJECTED, False),
        (Workflow.REVIEW_AND_APPROVE, _REJECTED, _APPROVED, False),
        (Workflow.REVIEW_AND_APPROVE, _REMOVED, _APPROVED, True),
        (Workflow.REVIEW_AND_APPROVE, _APPROVED, _PENDING, True),
        (Workflow.AUTO_PUBLISH, _PUBLISHED, _PUBLISHED, True),
        (Workflow.AUTO_PUBLISH, _REMOVED, _PUBLISHED, True),
        (Workflow.AUTO_PUBLISH, _PUBLISHED, _DRAFT, False),
    ],
)
def test_workflow_allows_only_its_changes_of_state(
    workflow: Workflow,
    from_state: RevisionState,
    to_state: RevisionState,
    allowed: bool,
) -> None:
    assert workflow.allows(from_state, to_state) == allowed


@pytest.mark.parametrize("workflow", list(Workflow))
def test_removed_is_reachable_but_never_public(workflow: Workflow) -> None:
    assert _REMOVED in workflow.states
    assert _REMOVED not in workflow.public_states
    assert all(state in workflow.states for state in workflow.public_states)
