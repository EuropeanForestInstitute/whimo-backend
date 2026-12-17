from dataclasses import dataclass
from uuid import UUID

from whimo.db.enums.notifications import NotificationStatus, NotificationType
from whimo.db.models import Group, Notification, Transaction
from whimo.notifications.schemas.dto import NotificationDTO
from whimo.transactions.mappers import TransactionsMapper
from whimo.users.mappers.users import UsersMapper

GROUP_CONTEXT_TYPES = (
    NotificationType.GROUP_JOIN_REQUESTED,
    NotificationType.GROUP_JOIN_ACCEPTED,
    NotificationType.GROUP_ADMIN_OFFERED,
)


@dataclass(slots=True)
class NotificationsMapper:
    @staticmethod
    def to_dto(notification: Notification) -> NotificationDTO:
        received_by = UsersMapper.to_dto(notification.received_by) if notification.received_by else None
        created_by = UsersMapper.to_dto(notification.created_by) if notification.created_by else None

        return NotificationDTO(
            id=notification.id,
            created_at=notification.created_at,
            data=notification.data,
            group_id=notification.group_id,
            # ---
            status=NotificationStatus(notification.status),
            type=NotificationType(notification.type),
            # ---
            received_by=received_by,
            created_by=created_by,
        )

    @staticmethod
    def to_dto_list(notifications: list[Notification]) -> list[NotificationDTO]:
        return [NotificationsMapper.to_dto(notification) for notification in notifications]

    @staticmethod
    def from_transaction(
        notification_type: NotificationType,
        transaction: Transaction,
        received_by_id: UUID,
        created_by_id: UUID | None = None,
    ) -> Notification:
        if received_by_id in (transaction.seller_id, transaction.seller_member_id):
            account_id = transaction.seller_id
        elif received_by_id in (transaction.buyer_id, transaction.buyer_member_id):
            account_id = transaction.buyer_id
        else:
            account_id = received_by_id
        transaction_dto = TransactionsMapper.to_dto(transaction, account_id, with_gadgets=False)  # type: ignore[arg-type]

        data = {
            "transaction": transaction_dto.model_dump(mode="json"),
        }

        return Notification(
            data=data,
            # ---
            status=NotificationStatus.PENDING,
            type=notification_type,
            # ---
            received_by_id=received_by_id,
            created_by_id=created_by_id,
            group=Group.objects.filter(account_id=account_id).first() if account_id != received_by_id else None,
        )

    @staticmethod
    def from_group(
        notification_type: NotificationType,
        group: Group,
        member_id: UUID,
        received_by_id: UUID,
        created_by_id: UUID | None = None,
    ) -> Notification:
        data = {"group_code": group.code, "group_name": group.name}
        if notification_type in (NotificationType.GROUP_INVITED, NotificationType.GROUP_JOIN_REQUESTED):
            data["member_id"] = str(member_id)

        return Notification(
            data=data,
            # ---
            status=NotificationStatus.PENDING,
            type=notification_type,
            # ---
            received_by_id=received_by_id,
            created_by_id=created_by_id,
            group=group if notification_type in GROUP_CONTEXT_TYPES else None,
        )
