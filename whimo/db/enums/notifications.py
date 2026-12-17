from enum import StrEnum


class NotificationStatus(StrEnum):
    PENDING = "pending"
    READ = "read"


class NotificationType(StrEnum):
    TRANSACTION_PENDING = "transaction_pending"
    TRANSACTION_ACCEPTED = "transaction_accepted"
    TRANSACTION_REJECTED = "transaction_rejected"
    TRANSACTION_EXPIRED = "transaction_expired"

    GEODATA_MISSING = "geodata_missing"
    GEODATA_UPDATED = "geodata_updated"

    GROUP_INVITED = "group_invited"
    GROUP_JOIN_REQUESTED = "group_join_requested"
    GROUP_JOIN_ACCEPTED = "group_join_accepted"
    GROUP_JOIN_REJECTED = "group_join_rejected"
    GROUP_REMOVED = "group_removed"
    GROUP_ADMIN_OFFERED = "group_admin_offered"
    GROUP_INACTIVE = "group_inactive"


class NotificationDeviceType(StrEnum):
    FCM = "fcm"
    APNS = "apns"
