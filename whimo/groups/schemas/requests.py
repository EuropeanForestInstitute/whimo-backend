import re
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, StringConstraints, model_validator

from whimo.common.schemas.base import BaseRequest, PaginationRequest
from whimo.common.validators.auth import normalize_email, normalize_phone
from whimo.db.enums import GadgetType
from whimo.db.enums.groups import GroupDecision
from whimo.groups.schemas.errors import InvalidIdentifierError, InvitationNameRequiredError

MemberName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=255),
    AfterValidator(lambda name: " ".join(name.split())),
]
GroupName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]

PHONE_PATTERN = re.compile(r"^\+\d{7,15}$")


class GroupMemberListStatus(StrEnum):
    ACTIVE = "active"
    INVITED = "invited"
    FORMER = "former"


class GroupCreateRequest(BaseRequest):
    name: MemberName
    group_name: GroupName | None = None


class GroupUpdateRequest(BaseRequest):
    group_name: GroupName | None


class GroupJoinRequest(BaseRequest):
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    name: MemberName


class GroupInviteRequest(BaseRequest):
    identifier: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

    @property
    def gadget_type(self) -> GadgetType | None:
        if "@" in self.identifier:
            return GadgetType.EMAIL
        if PHONE_PATTERN.match(self.identifier):
            return GadgetType.PHONE
        return None

    @property
    def contact(self) -> str:
        if self.gadget_type == GadgetType.EMAIL:
            try:
                return normalize_email(self.identifier)
            except ValueError as err:
                raise InvalidIdentifierError from err

        return normalize_phone(self.identifier)


class GroupDecisionRequest(BaseRequest):
    status: GroupDecision


class GroupInvitationDecisionRequest(GroupDecisionRequest):
    name: MemberName | None = None

    @model_validator(mode="after")
    def validate_name(self) -> "GroupInvitationDecisionRequest":
        if self.status == GroupDecision.ACCEPTED and not self.name:
            raise InvitationNameRequiredError

        return self


class GroupMemberListRequest(PaginationRequest):
    search: str | None = None
    status: GroupMemberListStatus = GroupMemberListStatus.ACTIVE
