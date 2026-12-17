from dataclasses import dataclass

from django.utils.translation import gettext_lazy as _
from push_notifications.apns_async import Alert
from push_notifications.models import APNSDevice, GCMDevice

from whimo.db.enums.notifications import NotificationDeviceType, NotificationType
from whimo.notifications.schemas.dto import DeviceDTO, NotificationDTO

APNS_ALERTS = {
    NotificationType.TRANSACTION_PENDING: (
        _("Transaction approval request"),
        _("A new transaction is waiting for your approval."),
    ),
    NotificationType.TRANSACTION_ACCEPTED: (_("Transaction accepted"), _("Your transaction was accepted.")),
    NotificationType.TRANSACTION_REJECTED: (_("Transaction rejected"), _("Your transaction was rejected.")),
    NotificationType.TRANSACTION_EXPIRED: (_("Transaction expired"), _("Your transaction expired without a response.")),
    NotificationType.GEODATA_MISSING: (
        _("Missing location request"),
        _("Location data is requested for your transaction."),
    ),
    NotificationType.GEODATA_UPDATED: (_("Geodata updated"), _("Location data was added to the transaction.")),
    NotificationType.GROUP_INVITED: (_("Group invitation"), _("You are invited to join %(group)s.")),
    NotificationType.GROUP_JOIN_REQUESTED: (_("Join request"), _("A new member wants to join %(group)s.")),
    NotificationType.GROUP_JOIN_ACCEPTED: (_("Joined group"), _("Your request to join %(group)s was accepted.")),
    NotificationType.GROUP_JOIN_REJECTED: (
        _("Join request declined"),
        _("Your request to join %(group)s was declined."),
    ),
    NotificationType.GROUP_REMOVED: (_("Removed from group"), _("You were removed from %(group)s.")),
    NotificationType.GROUP_ADMIN_OFFERED: (
        _("Admin role offered"),
        _("You are offered the admin role in %(group)s."),
    ),
    NotificationType.GROUP_INACTIVE: (_("Group is now inactive"), _("%(group)s is now inactive.")),
}


@dataclass(slots=True)
class NotificationsPushMapper:
    @staticmethod
    def to_dto(device: GCMDevice | APNSDevice) -> DeviceDTO:
        if isinstance(device, APNSDevice):
            device_type = NotificationDeviceType.APNS
        elif isinstance(device, GCMDevice):
            device_type = NotificationDeviceType.FCM
        else:
            raise NotImplementedError  # pragma: no cover

        return DeviceDTO(
            type=device_type,
            registration_id=device.registration_id,
        )

    @staticmethod
    def to_dto_list(devices: list[GCMDevice | APNSDevice]) -> list[DeviceDTO]:
        return [NotificationsPushMapper.to_dto(device) for device in devices]

    @staticmethod
    def to_apns_alert(notification: NotificationDTO) -> Alert:
        title, body = APNS_ALERTS[notification.type]
        data = notification.data or {}
        return Alert(title=str(title), body=str(body) % {"group": data.get("group_name") or data.get("group_code")})
