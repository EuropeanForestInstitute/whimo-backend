import json
import logging
from pathlib import Path

from celery import current_app
from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from firebase_admin.messaging import Message
from push_notifications.apns_async import TokenCredentials, apns_send_bulk_message
from push_notifications.exceptions import APNSError
from push_notifications.gcm import send_message as fcm_send_message
from push_notifications.models import APNSDevice, GCMDevice

from whimo.db.models import NotificationSettings
from whimo.notifications.mappers.notifications_push import NotificationsPushMapper
from whimo.notifications.schemas.dto import NotificationDTO

logger = logging.getLogger(__name__)

APNS_DEACTIVATED_ERRORS = frozenset({"Unregistered", "BadDeviceToken", "DeviceTokenNotForTopic"})


@current_app.task(
    autoretry_for=[Exception],
    retry_backoff=True,
    max_retries=3,
)
def send_gcm_push(notification_data: dict) -> None:
    notification = NotificationDTO(**notification_data)
    if not notification.received_by:
        return

    if not NotificationSettings.objects.filter(
        user_id=notification.received_by.id,
        type=notification.type,
        is_enabled=True,
    ).exists():
        return

    registration_ids = list(
        GCMDevice.objects.filter(
            user_id=notification.received_by.id,
            active=True,
            application_id=settings.PUSH_NOTIFICATIONS_SETTINGS_FCM_APP_ID,
        ).values_list("registration_id", flat=True)
    )
    if not registration_ids:
        return

    notification_json = json.dumps(notification_data, cls=DjangoJSONEncoder)
    message = Message(data={"data": notification_json})
    response = fcm_send_message(
        registration_ids,
        message,
        application_id=settings.PUSH_NOTIFICATIONS_SETTINGS_FCM_APP_ID,
    )

    if response and response.failure_count:
        errors = [str(item.exception) for item in response.responses if not item.success]
        logger.warning(
            "FCM push failed for %d/%d devices of user %s: %s",
            response.failure_count,
            len(response.responses),
            notification.received_by.id,
            ", ".join(errors),
        )


@current_app.task(
    autoretry_for=[Exception],
    retry_backoff=True,
    max_retries=3,
)
def send_apns_push(notification_data: dict) -> None:
    notification = NotificationDTO(**notification_data)
    if not notification.received_by:
        return

    if not NotificationSettings.objects.filter(
        user_id=notification.received_by.id,
        type=notification.type,
        is_enabled=True,
    ).exists():
        return

    registration_ids = list(
        APNSDevice.objects.filter(
            user_id=notification.received_by.id,
            active=True,
            application_id=settings.PUSH_NOTIFICATIONS_SETTINGS_APNS_APP_ID,
        ).values_list("registration_id", flat=True)
    )
    if not registration_ids:
        return

    creds = _get_apns_credentials(settings.PUSH_NOTIFICATIONS_SETTINGS_APNS_APP_ID)

    try:
        apns_send_bulk_message(
            registration_ids=registration_ids,
            alert=NotificationsPushMapper.to_apns_alert(notification),
            application_id=settings.PUSH_NOTIFICATIONS_SETTINGS_APNS_APP_ID,
            creds=creds,  # type: ignore[arg-type]
            sound="default",
            extra={"whimo_event": notification.model_dump(mode="json")},
            mutable_content=True,
        )
    except APNSError as exc:
        if not _is_only_deactivated_apns_error(exc):
            raise
        logger.warning("APNS push deactivated invalid device tokens for user %s: %s", notification.received_by.id, exc)


def _get_apns_credentials(application_id: str) -> TokenCredentials | None:
    applications = settings.PUSH_NOTIFICATIONS_SETTINGS.get("APPLICATIONS")
    app_config = applications.get(application_id) if isinstance(applications, dict) else None
    if not isinstance(app_config, dict) or "AUTH_KEY_PATH" not in app_config:
        return None
    return TokenCredentials(
        key=Path(app_config["AUTH_KEY_PATH"]).read_text(encoding="utf-8"),
        key_id=app_config["AUTH_KEY_ID"],
        team_id=app_config["TEAM_ID"],
    )


def _is_only_deactivated_apns_error(exc: APNSError) -> bool:
    _, separator, raw_errors = str(exc).partition("errors: ")
    if not separator:
        return False
    errors = {item.strip() for item in raw_errors.split(",") if item.strip()}
    return bool(errors) and errors <= APNS_DEACTIVATED_ERRORS
