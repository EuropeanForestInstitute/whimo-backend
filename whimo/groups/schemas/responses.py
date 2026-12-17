from django.utils.translation import gettext_lazy as _
from django_stubs_ext import StrPromise

from whimo.common.schemas.base import MessageResponse


class GroupJoinRequestCancelledResponse(MessageResponse):
    message: StrPromise = _("Join request cancelled")


class GroupJoinRequestResentResponse(MessageResponse):
    message: StrPromise = _("Join request sent again")


class GroupRemovalSeenResponse(MessageResponse):
    message: StrPromise = _("Removal marked as seen")


class GroupRequestUpdatedResponse(MessageResponse):
    message: StrPromise = _("Join request updated")


class GroupMemberRemovedResponse(MessageResponse):
    message: StrPromise = _("Member removed")


class GroupAdminOfferSentResponse(MessageResponse):
    message: StrPromise = _("Admin offer sent")
