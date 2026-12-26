"""The workflows of versioned entities: their states, the allowed changes of state and the public states."""

from enum import Enum
from enum import StrEnum
from enum import auto
from typing import NamedTuple
from typing import final


# WARNING: Changing the `RevisionState` enum requires also creating a database
#          migration to update the check constraints in the database.
@final
class RevisionState(StrEnum):
    """The workflow state of a revision."""

    DRAFT = auto()
    PENDING = auto()
    APPROVED = auto()
    REJECTED = auto()
    PUBLISHED = auto()
    REMOVED = auto()


# WARNING: Changing the `RevisionAction` enum requires also creating a database
#          migration to update the check constraints in the database.
@final
class RevisionAction(StrEnum):
    """What a revision did to its entity."""

    CREATED = auto()
    EDITED = auto()
    SUBMITTED = auto()
    APPROVED = auto()
    REJECTED = auto()
    PUBLISHED = auto()
    WITHDRAWN = auto()
    REMOVED = auto()
    RESTORED = auto()


@final
class _StateTransition(NamedTuple):
    """A change of state from the previous revision to a new one. Equal states stand for a new revision that keeps
    the state.
    """

    from_: RevisionState
    to: RevisionState


@final
class _WorkflowRules(NamedTuple):
    # The states that the first revision of an entity may have.
    initial_states: frozenset[RevisionState]
    # The allowed changes of state.
    transitions: frozenset[_StateTransition]
    # The states whose revisions the public may see.
    public_states: frozenset[RevisionState]


_DRAFT = RevisionState.DRAFT
_PENDING = RevisionState.PENDING
_APPROVED = RevisionState.APPROVED
_REJECTED = RevisionState.REJECTED
_PUBLISHED = RevisionState.PUBLISHED
_REMOVED = RevisionState.REMOVED


@final
class Workflow(Enum):
    """A set of states, the allowed changes between them, and the states that are public."""

    _value_: _WorkflowRules

    DRAFT_AND_PUBLISH = _WorkflowRules(
        initial_states=frozenset({_DRAFT, _PUBLISHED}),
        transitions=frozenset({
            _StateTransition(_DRAFT, _DRAFT),
            _StateTransition(_DRAFT, _PUBLISHED),
            _StateTransition(_DRAFT, _REMOVED),
            _StateTransition(_PUBLISHED, _PUBLISHED),
            _StateTransition(_PUBLISHED, _DRAFT),
            _StateTransition(_PUBLISHED, _REMOVED),
            _StateTransition(_REMOVED, _DRAFT),
            _StateTransition(_REMOVED, _PUBLISHED),
        }),
        public_states=frozenset({_PUBLISHED}),
    )
    REVIEW_AND_APPROVE = _WorkflowRules(
        initial_states=frozenset({_DRAFT, _PENDING, _APPROVED}),
        transitions=frozenset({
            _StateTransition(_DRAFT, _DRAFT),
            _StateTransition(_DRAFT, _PENDING),
            _StateTransition(_DRAFT, _APPROVED),
            _StateTransition(_DRAFT, _REMOVED),
            _StateTransition(_PENDING, _PENDING),
            _StateTransition(_PENDING, _DRAFT),
            _StateTransition(_PENDING, _APPROVED),
            _StateTransition(_PENDING, _REJECTED),
            _StateTransition(_PENDING, _REMOVED),
            _StateTransition(_APPROVED, _APPROVED),
            _StateTransition(_APPROVED, _DRAFT),
            _StateTransition(_APPROVED, _PENDING),
            _StateTransition(_APPROVED, _REMOVED),
            _StateTransition(_REJECTED, _DRAFT),
            _StateTransition(_REJECTED, _PENDING),
            _StateTransition(_REJECTED, _REMOVED),
            _StateTransition(_REMOVED, _DRAFT),
            _StateTransition(_REMOVED, _PENDING),
            _StateTransition(_REMOVED, _APPROVED),
        }),
        public_states=frozenset({_APPROVED}),
    )
    AUTO_PUBLISH = _WorkflowRules(
        initial_states=frozenset({_PUBLISHED}),
        transitions=frozenset({
            _StateTransition(_PUBLISHED, _PUBLISHED),
            _StateTransition(_PUBLISHED, _REMOVED),
            _StateTransition(_REMOVED, _PUBLISHED),
        }),
        public_states=frozenset({_PUBLISHED}),
    )

    @property
    def states(self) -> frozenset[RevisionState]:
        """All states that revisions of this workflow can have."""
        return self.value.initial_states | frozenset(
            state for transition in self.value.transitions for state in (transition.from_, transition.to)
        )

    @property
    def public_states(self) -> frozenset[RevisionState]:
        return self.value.public_states

    def allows(self, from_state: RevisionState | None, to_state: RevisionState) -> bool:
        """Whether a new revision may have `to_state` after a revision with `from_state`. `None` as `from_state`
        stands for the first revision of an entity.
        """
        if from_state is None:
            return to_state in self.value.initial_states
        return _StateTransition(from_state, to_state) in self.value.transitions
