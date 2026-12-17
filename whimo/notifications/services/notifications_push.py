from dataclasses import dataclass
from uuid import UUID

from django.conf import settings
from push_notifications.models import APNSDevice, GCMDevice

from whimo.common.test_mode import is_test_mode
from whimo.common.utils import get_user_model
from whimo.contrib.tasks.notifications import send_apns_push, send_gcm_push
from whimo.db.enums.groups import GroupMemberStatus
from whimo.db.enums.notifications import NotificationDeviceType, NotificationType
from whimo.db.models import GroupMember, Notification, NotificationSettings
from whimo.notifications.mappers.notifications import NotificationsMapper
from whimo.notifications.schemas.requests import DeviceAddRequest

User = get_user_model()


@dataclass(slots=True)
class NotificationsPushService:
    @staticmethod
    def list_devices(user_id: UUID) -> list[GCMDevice | APNSDevice]:
        gcm_devices = GCMDevice.objects.filter(user_id=user_id)
        apns_devices = APNSDevice.objects.filter(user_id=user_id)
        return list(gcm_devices) + list(apns_devices)

    @staticmethod
    def add_device(user_id: UUID, request: DeviceAddRequest) -> None:
        if request.type == NotificationDeviceType.FCM:
            GCMDevice.objects.update_or_create(
                registration_id=request.registration_id,
                defaults={
                    "user_id": user_id,
                    "application_id": settings.PUSH_NOTIFICATIONS_SETTINGS_FCM_APP_ID,
                    "active": True,
                },
            )
            return

        APNSDevice.objects.update_or_create(
            registration_id=request.registration_id,
            defaults={
                "user_id": user_id,
                "application_id": settings.PUSH_NOTIFICATIONS_SETTINGS_APNS_APP_ID,
                "active": True,
            },
        )

    @staticmethod
    def send_push(notifications_ids: list[UUID]) -> None:
        if not notifications_ids or is_test_mode():
            return

        notifications = list(
            Notification.objects.filter(id__in=notifications_ids).prefetch_related(
                User.objects.generate_prefetch_gadgets("received_by__"),
                User.objects.generate_prefetch_gadgets("created_by__"),
            )
        )
        if not notifications:
            return

        user_ids = {notification.received_by_id for notification in notifications}
        enabled_types = NotificationsPushService._get_enabled_types(notifications, user_ids)
        acting_groups = dict(
            GroupMember.objects.filter(user_id__in=user_ids, status=GroupMemberStatus.ACTIVE).values_list(
                "user_id", "group_id"
            )
        )

        for notification in notifications:
            if (notification.received_by_id, notification.type) not in enabled_types:
                continue

            if notification.created_by_id and notification.created_by_id == notification.received_by_id:
                continue

            is_personal_geodata = notification.type == NotificationType.GEODATA_MISSING and not notification.group_id
            if notification.group_id != acting_groups.get(notification.received_by_id) and not is_personal_geodata:
                continue

            notification_data = NotificationsMapper.to_dto(notification).model_dump()
            send_gcm_push.delay(notification_data)
            send_apns_push.delay(notification_data)

    @staticmethod
    def _get_enabled_types(
        notifications: list[Notification], user_ids: set[UUID]
    ) -> set[tuple[UUID, NotificationType]]:
        notification_types = {notification.type for notification in notifications}
        settings = NotificationSettings.objects.filter(
            user_id__in=user_ids,
            type__in=notification_types,
            is_enabled=True,
        ).values_list("user_id", "type")
        return {(user_id, NotificationType(setting_type)) for user_id, setting_type in settings}
