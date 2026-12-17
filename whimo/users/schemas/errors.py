from django.utils.translation import gettext_lazy as _

from whimo.common.schemas.errors import BadRequest, Conflict


class InvalidCurrentPasswordError(BadRequest):
    message = _("Current password is incorrect")
    code = "users.invalid_current_password"


class LastVerifiedGadgetError(BadRequest):
    message = _("Cannot delete the last verified gadget")
    code = "users.last_verified_gadget"


class ExactlyOneIdentifierRequiredError(BadRequest):
    message = _("Exactly one identifier must be specified")


class ProfileInGroupError(Conflict):
    message = _("Leave the group before deleting the account")
    code = "users.in_group"
