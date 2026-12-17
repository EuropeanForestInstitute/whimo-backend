from datetime import datetime

from django.utils.translation import gettext_lazy as _

from whimo.common.schemas.errors import BadRequest, Conflict, Forbidden, NotFound


class GroupNotFoundError(NotFound):
    message = _("Group not found")
    code = "groups.not_found"


class GroupUserNotFoundError(NotFound):
    message = _("User not found")
    code = "groups.user_not_found"


class NotGroupMemberError(Forbidden):
    message = _("You are not a member of a group")
    code = "groups.not_member"


class GroupAdminRequiredError(Forbidden):
    message = _("Only a group admin can do this")
    code = "groups.admin_required"


class AlreadyInGroupError(Conflict):
    message = _("You are already a member of a group")
    code = "groups.already_member"


class JoinRequestPendingError(Conflict):
    message = _("You already have a pending join request")
    code = "groups.request_pending"


class UserAlreadyInGroupError(Conflict):
    message = _("This user is already a member of the group or invited to it")
    code = "groups.user_already_member"


class NoLongerAvailableError(Conflict):
    message = _("This is no longer available")
    code = "groups.no_longer_available"


class AlreadyAdminError(Conflict):
    message = _("This member is already an admin")
    code = "groups.already_admin"


class AdminOfferPendingError(Conflict):
    message = _("An admin offer to this member is still pending")
    code = "groups.offer_pending"


class LastAdminError(Conflict):
    message = _("Make another member an admin before leaving the group")
    code = "groups.last_admin"


class MemberNameTakenError(Conflict):
    message = _("This name is already used in the group, enter another one")
    code = "groups.name_taken"


class RestoreUnavailableError(Conflict):
    message = _("There is no group you can restore")
    code = "groups.restore_unavailable"


class MembershipInactiveError(Conflict):
    message = _("The transaction was made after your group membership ended")
    code = "groups.membership_inactive"

    def __init__(self, left_at: datetime) -> None:
        self.errors = {"left_at": left_at}


class CannotRemoveSelfError(BadRequest):
    message = _("Leave the group instead of removing yourself")
    code = "groups.cannot_remove_self"


class CannotRemoveAdminError(Forbidden):
    message = _("An admin cannot be removed from the group")
    code = "groups.cannot_remove_admin"


class InvalidIdentifierError(BadRequest):
    message = _("Enter a User ID, an email or a phone number")
    code = "groups.invalid_identifier"


class InvitationNameRequiredError(BadRequest):
    message = _("Name is required to accept an invitation")
    code = "groups.invitation_name_required"
