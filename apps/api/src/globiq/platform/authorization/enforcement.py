"""Bind one owner operation to the trusted context, the action registry and the tenant scopes."""
from django.db import connection

from ..identity import tenancy
from ..identity.membership.errors import AuthorityUnavailable, Denied, SessionEnded
from ..identity.membership.models import Membership, MembershipStatus
from . import eligibility
from .registry import DataPath
from .trusted_context import NOT_AUTHENTICATED, Outcome as ContextOutcome, Phase, TrustedContext

READ = (DataPath.DATABASE_READ,)
CHANGE = (DataPath.DATABASE_READ, DataPath.DATABASE_WRITE, DataPath.AUDIT)
LINKED_CHANGE = (*CHANGE, DataPath.RELATIONSHIP)


class OwnerOperation:
    """One run of one protected operation. The owner's code names the action and paths, never the client.

    The first `qualify` pins the session, person, company and membership. Every later one reads the
    current facts again, and discards the earlier decision and scopes. An operation that the approved
    registry does not name passes `action=None`: it gets the trusted context only, and no scope.
    """

    def __init__(self, request, action=None, paths=()):
        if (action is None) != (not paths):
            raise TypeError("An action and its data paths belong together")
        self.action, self._paths = action, tuple(paths)
        self._context, self._phase = TrustedContext(request), Phase.INITIAL
        self._scopes, self.actor, self.basis = {}, None, None

    def qualify(self):
        self._scopes, self.actor, self.basis = {}, None, None
        resolved = self._context.resolve(self._phase, requires_qualified_person=False)
        if resolved.reason in NOT_AUTHENTICATED:
            raise SessionEnded
        if resolved.outcome is ContextOutcome.UNKNOWN:
            raise AuthorityUnavailable
        if resolved.outcome is not ContextOutcome.RESOLVED:
            raise Denied
        if self.action is not None:
            decision = eligibility.evaluate(self.action, resolved)
            if decision.outcome is eligibility.Outcome.UNKNOWN:
                raise AuthorityUnavailable
            if not eligibility.fits(decision, self.action, resolved):
                raise Denied
            for path in self._paths:
                answer = eligibility.issue_scope(self.action, path, resolved, issued_for=self)
                if answer.outcome is eligibility.Outcome.UNKNOWN:
                    raise AuthorityUnavailable
                if answer.outcome is not eligibility.Outcome.SCOPED or not eligibility.scope_fits(
                    answer.scope, action=self.action, path=path, actor=resolved.actor, issued_for=self,
                ):
                    raise Denied
                self._scopes[path] = answer.scope
            self.basis = decision.basis
        if connection.in_atomic_block:
            # The owner's queries of this transaction see this company only. A later check proves it again.
            tenancy.enter(resolved.actor.organization_id, tenancy.Basis.ACTOR)
        self._phase, self.actor = Phase.UNDER_LOCK, resolved.actor
        return resolved.actor

    def member(self, roles):
        """The current membership row of the qualified actor, for the owner's own role guard."""
        with tenancy.in_transaction():
            actor = self.qualify()
            row = Membership.objects.filter(
                pk=actor.membership_id, organization_id=actor.organization_id, user_id=actor.user_id,
                status=MembershipStatus.ACTIVE,
            ).first()
        if row is None or row.role not in roles:
            raise Denied
        return row
