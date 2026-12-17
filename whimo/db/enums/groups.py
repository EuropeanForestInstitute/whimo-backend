from enum import StrEnum


class GroupMemberRole(StrEnum):
    ADMIN = "admin"
    MEMBER = "member"


class GroupMemberStatus(StrEnum):
    INVITED = "invited"
    REQUESTED = "requested"
    ACTIVE = "active"
    DECLINED = "declined"
    CANCELLED = "cancelled"
    LEFT = "left"
    REMOVED = "removed"


class GroupDecision(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class GroupEventType(StrEnum):
    CREATED = "created"
    JOINED = "joined"
    LEFT = "left"
    REMOVED = "removed"
    MADE_ADMIN = "made_admin"
    RENAMED = "renamed"
