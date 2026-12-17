from django.utils.translation import gettext_lazy as _

from whimo.common.schemas.errors import BadRequest


class InvalidUpdateStatusError(BadRequest):
    message = _("Invalid update status")
