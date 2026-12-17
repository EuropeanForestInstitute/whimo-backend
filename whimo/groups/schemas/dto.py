from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel

from whimo.common.schemas.dto import BaseModelDTO
from whimo.db.enums.groups import GroupEventType, GroupMemberStatus


class GroupStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class GroupInvitationBlockedReason(StrEnum):
    IN_GROUP = "in_group"
    NO_LONGER_AVAILABLE = "no_longer_available"


class GroupRefDTO(BaseModel):
    code: str
    name: str | None


class GroupSummaryDTO(GroupRefDTO):
    created_at: datetime
    members_count: int


class GroupPersonDTO(BaseModel):
    username: str
    name: str | None


class GroupDTO(GroupSummaryDTO):
    id: UUID
    status: GroupStatus
    is_admin: bool
    join_requests_count: int | None
    unseen_join_requests_count: int | None
    invitations_count: int


class GroupAdminOfferDTO(BaseModel):
    group: GroupSummaryDTO
    offered_by: GroupPersonDTO
    offered_at: datetime


class GroupJoinRequestDTO(BaseModelDTO):
    group: GroupRefDTO
    name: str
    created_at: datetime
    resent_at: datetime | None
    ends_inactive_group: bool


class GroupInactiveDTO(BaseModel):
    group: GroupRefDTO
    inactive_since: datetime
    restorable_until: datetime


class GroupRemovalDTO(BaseModel):
    group: GroupRefDTO
    removed_at: datetime


class GroupAccountStatusDTO(BaseModel):
    group: GroupDTO | None
    member_id: UUID | None
    admin_offer: GroupAdminOfferDTO | None
    join_request: GroupJoinRequestDTO | None
    inactive_group: GroupInactiveDTO | None
    removal: GroupRemovalDTO | None
    invitations_count: int


class GroupMemberDTO(BaseModelDTO):
    user_id: UUID | None
    username: str | None
    name: str | None
    invited_contact: str | None
    is_admin: bool
    admin_offered_at: datetime | None
    status: GroupMemberStatus
    created_at: datetime
    joined_at: datetime | None


class GroupMemberProfileDTO(GroupMemberDTO):
    email: str | None
    phone: str | None
    transactions_count: int
    last_synced_at: datetime | None


class GroupJoinRequestAdminDTO(GroupMemberDTO):
    is_seen: bool
    is_available: bool
    email: str | None
    phone: str | None


class GroupInvitationDTO(BaseModelDTO):
    group: GroupSummaryDTO
    invited_by: GroupPersonDTO
    created_at: datetime
    status: GroupMemberStatus
    can_accept: bool
    blocked_reason: GroupInvitationBlockedReason | None
    ends_inactive_group: bool


class GroupEventDTO(BaseModelDTO):
    type: GroupEventType
    created_at: datetime
    actor: GroupPersonDTO
    member: GroupPersonDTO | None
    group_name: str | None
