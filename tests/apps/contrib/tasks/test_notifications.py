from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from django.test import override_settings
from django.utils import timezone
from push_notifications.apns_async import TokenCredentials
from push_notifications.exceptions import APNSError

from tests.factories.users import UserFactory
from whimo.contrib.tasks.notifications import send_apns_push, send_gcm_push
from whimo.db.enums.notifications import NotificationStatus, NotificationType
from whimo.notifications.schemas.dto import NotificationDTO

pytestmark = [pytest.mark.django_db]


def _payload(user_id: str | None = None, username: str = "tester") -> dict[str, Any]:
    received_by = {"id": user_id, "username": username, "gadgets": []} if user_id else None
    return {
        "id": str(uuid4()),
        "created_at": timezone.now().isoformat(),
        "type": NotificationType.GEODATA_MISSING.value,
        "status": NotificationStatus.PENDING.value,
        "received_by": received_by,
        "created_by": None,
        "data": {},
    }


class TestNotificationTasks:
    def test_send_gcm_push_no_received_by(self) -> None:
        assert send_gcm_push(_payload()) is None

    @patch("whimo.contrib.tasks.notifications.GCMDevice")
    @patch("whimo.contrib.tasks.notifications.NotificationSettings")
    def test_send_gcm_push_no_settings(self, mock_settings: MagicMock, mock_gcm_device: MagicMock) -> None:
        user = UserFactory.create()
        mock_settings.objects.filter.return_value.exists.return_value = False

        assert send_gcm_push(_payload(str(user.id), user.username)) is None
        mock_gcm_device.objects.filter.assert_not_called()

    @patch("whimo.contrib.tasks.notifications.logger")
    @patch("whimo.contrib.tasks.notifications.fcm_send_message")
    @patch("whimo.contrib.tasks.notifications.GCMDevice")
    @patch("whimo.contrib.tasks.notifications.NotificationSettings")
    def test_send_gcm_push_no_active_devices(
        self,
        mock_settings: MagicMock,
        mock_gcm_device: MagicMock,
        mock_fcm_send: MagicMock,
        mock_logger: MagicMock,
    ) -> None:
        user_id = str(uuid4())
        mock_settings.objects.filter.return_value.exists.return_value = True
        mock_gcm_device.objects.filter.return_value.values_list.return_value = []

        send_gcm_push(_payload(user_id))

        mock_fcm_send.assert_not_called()
        mock_logger.warning.assert_not_called()

    @patch("whimo.contrib.tasks.notifications.logger")
    @patch("whimo.contrib.tasks.notifications.fcm_send_message")
    @patch("whimo.contrib.tasks.notifications.GCMDevice")
    @patch("whimo.contrib.tasks.notifications.NotificationSettings")
    def test_send_gcm_push_filters_active_and_logs_failures(
        self,
        mock_settings: MagicMock,
        mock_gcm_device: MagicMock,
        mock_fcm_send: MagicMock,
        mock_logger: MagicMock,
    ) -> None:
        user_id = str(uuid4())
        mock_settings.objects.filter.return_value.exists.return_value = True
        mock_gcm_device.objects.filter.return_value.values_list.return_value = ["tok1", "tok2"]
        mock_fcm_send.return_value = SimpleNamespace(
            failure_count=1,
            responses=[
                SimpleNamespace(success=True, exception=None),
                SimpleNamespace(success=False, exception=RuntimeError("NotRegistered")),
            ],
        )

        send_gcm_push(_payload(user_id))

        mock_gcm_device.objects.filter.assert_called_once_with(
            user_id=mock_gcm_device.objects.filter.call_args.kwargs["user_id"],
            active=True,
            application_id="fcm",
        )
        mock_fcm_send.assert_called_once()
        mock_logger.warning.assert_called_once()

    @patch("whimo.contrib.tasks.notifications.logger")
    @patch("whimo.contrib.tasks.notifications.fcm_send_message")
    @patch("whimo.contrib.tasks.notifications.GCMDevice")
    @patch("whimo.contrib.tasks.notifications.NotificationSettings")
    def test_send_gcm_push_succeeds_without_warnings(
        self,
        mock_settings: MagicMock,
        mock_gcm_device: MagicMock,
        mock_fcm_send: MagicMock,
        mock_logger: MagicMock,
    ) -> None:
        user_id = str(uuid4())
        mock_settings.objects.filter.return_value.exists.return_value = True
        mock_gcm_device.objects.filter.return_value.values_list.return_value = ["tok1"]
        mock_fcm_send.return_value = SimpleNamespace(failure_count=0, responses=[SimpleNamespace(success=True)])

        send_gcm_push(_payload(user_id))

        mock_fcm_send.assert_called_once()
        mock_logger.warning.assert_not_called()

    def test_send_apns_push_no_received_by(self) -> None:
        assert send_apns_push(_payload()) is None

    @patch("whimo.contrib.tasks.notifications.APNSDevice")
    @patch("whimo.contrib.tasks.notifications.NotificationSettings")
    def test_send_apns_push_no_settings(self, mock_settings: MagicMock, mock_apns_device: MagicMock) -> None:
        user = UserFactory.create()
        mock_settings.objects.filter.return_value.exists.return_value = False

        assert send_apns_push(_payload(str(user.id), user.username)) is None
        mock_apns_device.objects.filter.assert_not_called()

    @patch("whimo.contrib.tasks.notifications.apns_send_bulk_message")
    @patch("whimo.contrib.tasks.notifications.APNSDevice")
    @patch("whimo.contrib.tasks.notifications.NotificationSettings")
    def test_send_apns_push_no_active_devices(
        self,
        mock_settings: MagicMock,
        mock_apns_device: MagicMock,
        mock_apns_send: MagicMock,
    ) -> None:
        user_id = str(uuid4())
        mock_settings.objects.filter.return_value.exists.return_value = True
        mock_apns_device.objects.filter.return_value.values_list.return_value = []

        send_apns_push(_payload(user_id))

        mock_apns_send.assert_not_called()

    @pytest.mark.parametrize("notification_type", list(NotificationType))
    @pytest.mark.parametrize("group_name", ["Coop", None])
    @patch("whimo.contrib.tasks.notifications.apns_send_bulk_message")
    @patch("whimo.contrib.tasks.notifications.APNSDevice")
    @patch("whimo.contrib.tasks.notifications.NotificationSettings")
    def test_send_apns_push_sends_alert_text_and_event(
        self,
        mock_settings: MagicMock,
        mock_apns_device: MagicMock,
        mock_apns_send: MagicMock,
        group_name: str | None,
        notification_type: NotificationType,
    ) -> None:
        mock_settings.objects.filter.return_value.exists.return_value = True
        mock_apns_device.objects.filter.return_value.values_list.return_value = ["apns-tok"]
        payload = {
            **_payload(str(uuid4())),
            "type": notification_type.value,
            "data": {"group_code": "9F3A12BC", "group_name": group_name},
        }

        send_apns_push(payload)

        call_kwargs = mock_apns_send.call_args.kwargs
        assert call_kwargs["alert"].title
        assert ((group_name or "9F3A12BC") in call_kwargs["alert"].body) == notification_type.startswith("group_")
        assert call_kwargs["sound"] == "default"
        assert call_kwargs["extra"] == {"whimo_event": NotificationDTO(**payload).model_dump(mode="json")}

    @patch("whimo.contrib.tasks.notifications.apns_send_bulk_message")
    @patch("whimo.contrib.tasks.notifications.APNSDevice")
    @patch("whimo.contrib.tasks.notifications.NotificationSettings")
    def test_send_apns_push_uses_token_credentials_from_p8_content(
        self,
        mock_settings: MagicMock,
        mock_apns_device: MagicMock,
        mock_apns_send: MagicMock,
        tmp_path: Path,
    ) -> None:
        key_file = tmp_path / "apns.p8"
        key_file.write_text("-----BEGIN PRIVATE KEY-----\ntest-key\n-----END PRIVATE KEY-----\n", encoding="utf-8")

        user_id = str(uuid4())
        mock_settings.objects.filter.return_value.exists.return_value = True
        mock_apns_device.objects.filter.return_value.values_list.return_value = ["apns-tok"]

        push_settings = {
            "CONFIG": "push_notifications.conf.AppConfig",
            "APPLICATIONS": {
                "apns": {
                    "PLATFORM": "APNS",
                    "AUTH_KEY_PATH": str(key_file),
                    "AUTH_KEY_ID": "3XTY49A8LS",
                    "TEAM_ID": "3SUQT77RQD",
                    "TOPIC": "com.maddevs.Whimo.dev",
                    "USE_SANDBOX": True,
                },
            },
        }
        with override_settings(PUSH_NOTIFICATIONS_SETTINGS=push_settings):
            send_apns_push(_payload(user_id))

        call_kwargs = mock_apns_send.call_args.kwargs
        assert call_kwargs["registration_ids"] == ["apns-tok"]
        assert call_kwargs["mutable_content"] is True
        assert call_kwargs["creds"] == TokenCredentials(
            key=key_file.read_text(encoding="utf-8"),
            key_id="3XTY49A8LS",
            team_id="3SUQT77RQD",
        )

    @patch("whimo.contrib.tasks.notifications.logger")
    @patch("whimo.contrib.tasks.notifications.apns_send_bulk_message")
    @patch("whimo.contrib.tasks.notifications.APNSDevice")
    @patch("whimo.contrib.tasks.notifications.NotificationSettings")
    def test_send_apns_push_ignores_deactivated_token_errors(
        self,
        mock_settings: MagicMock,
        mock_apns_device: MagicMock,
        mock_apns_send: MagicMock,
        mock_logger: MagicMock,
    ) -> None:
        user_id = str(uuid4())
        mock_settings.objects.filter.return_value.exists.return_value = True
        mock_apns_device.objects.filter.return_value.values_list.return_value = ["apns-tok"]
        mock_apns_send.side_effect = APNSError("One or more errors failed with errors: BadDeviceToken, Unregistered")

        send_apns_push(_payload(user_id))

        mock_logger.warning.assert_called_once()

    @pytest.mark.parametrize(
        "error_message",
        [
            "One or more errors failed with errors: TimeoutError",
            "Unexpected APNS error",
        ],
    )
    @patch("whimo.contrib.tasks.notifications.apns_send_bulk_message")
    @patch("whimo.contrib.tasks.notifications.APNSDevice")
    @patch("whimo.contrib.tasks.notifications.NotificationSettings")
    def test_send_apns_push_reraises_transient_apns_errors(
        self,
        mock_settings: MagicMock,
        mock_apns_device: MagicMock,
        mock_apns_send: MagicMock,
        error_message: str,
    ) -> None:
        user_id = str(uuid4())
        mock_settings.objects.filter.return_value.exists.return_value = True
        mock_apns_device.objects.filter.return_value.values_list.return_value = ["apns-tok"]
        mock_apns_send.side_effect = APNSError(error_message)

        with pytest.raises(APNSError):
            send_apns_push(_payload(user_id))
