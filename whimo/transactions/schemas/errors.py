from decimal import Decimal
from uuid import UUID

from django.utils.translation import gettext_lazy as _

from whimo.common.schemas.errors import BadRequest, Conflict, InternalServerError, NotFound


class CommodityGroupRequiredError(BadRequest):
    message = _("Commodity group is required")


class OnlyAcceptedStatusAllowedError(BadRequest):
    message = _("Only accepted status is allowed")


class PartialLocationError(BadRequest):
    message = _("Location must be complete or must be empty")


class LocationFileMustBeProvidedError(BadRequest):
    message = _("Location file must be provided for this location type")


class LocationFileNotSupportedError(BadRequest):
    message = _("Location file is not supported for this location type")


class LocationFileInvalidSyntaxError(BadRequest):
    message = _("Location file syntax is invalid")


class InvalidStatusUpdateError(BadRequest):
    message = _("Transaction can only be accepted or rejected")


class RecipientConflictError(Conflict):
    message = _("Transaction recipient cannot be the same as the user")


class RecipientInSameGroupError(Conflict):
    message = _("Transaction recipient is a member of the same group")
    code = "transactions.recipient_in_same_group"


class RecipientIsNotSpecifiedError(NotFound):
    message = _("Transaction recipient is not specified")


class RecipientNotFoundError(NotFound):
    message = _("Transaction recipient not found")
    code = "transactions.recipient_not_found"


class LocationFileUploadError(InternalServerError):
    message = _("Location file upload error")


class LocationFileDownloadError(InternalServerError):
    message = _("Location file download error")


class RecipientInvalidError(BadRequest):
    message = _("Transaction recipient data must contain only one identifier at a time")


class InvalidLatitudeError(BadRequest):
    message = _("Latitude must be between -90 and 90 degrees")


class InvalidLongitudeError(BadRequest):
    message = _("Longitude must be between -180 and 180 degrees")


class InsufficientHarvestSeasonBalanceError(Conflict):
    message = _("Insufficient balance for the selected harvest season")
    code = "transactions.insufficient_harvest_season_balance"

    def __init__(self, harvest_season_id: UUID, available_volume: Decimal, requested_volume: Decimal) -> None:
        self.errors = {
            "harvest_season_id": harvest_season_id,
            "available_volume": available_volume,
            "requested_volume": requested_volume,
        }


class ClientCreatedAtInFutureError(BadRequest):
    message = _("The transaction time cannot be in the future")
    code = "transactions.client_created_at_in_future"


class ConversionDuplicateInputCommodityError(BadRequest):
    message = _("Duplicate commodity in inputs")


class ConversionDuplicateOutputCommodityError(BadRequest):
    message = _("Duplicate commodity in outputs")


class RecipeNotFoundError(NotFound):
    message = _("Conversion recipe not found")


class InvalidRecipeOverrideError(BadRequest):
    message = _("Override commodity not found in recipe")


class AtLeastOneInputRequiredError(BadRequest):
    message = _("At least one input must have quantity greater than zero")


class ActiveHarvestSeasonNotConfiguredError(Conflict):
    message = _("No active harvest season covers this commodity")
    code = "harvest_seasons.active_not_configured"


class CommodityNotInHarvestSeasonError(BadRequest):
    message = _("Harvest season does not cover this commodity")
    code = "harvest_seasons.commodity_not_in_season"

    def __init__(self, harvest_season_id: UUID, commodity_id: UUID) -> None:
        self.errors = {"harvest_season_id": harvest_season_id, "commodity_id": commodity_id}


class CommodityArchivedError(BadRequest):
    message = _("Commodity is archived")
    code = "commodities.archived"

    def __init__(self, commodity_id: UUID) -> None:
        self.errors = {"commodity_id": commodity_id}
