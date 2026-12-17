from http import HTTPStatus

import pytest
from django.urls import reverse
from push_notifications.models import APNSDevice, GCMDevice
from syrupy import SnapshotAssertion

from tests.factories.notifications import APNSDeviceFactory, GCMDeviceFactory
from tests.factories.users import UserFactory
from tests.helpers.clients import APIClient
from whimo.db.enums.notifications import NotificationDeviceType
from whimo.notifications.schemas.requests import DeviceAddRequest

pytestmark = [pytest.mark.django_db]


class TestNotificationDevicesAdd:
    URL = reverse("notification_devices")

    @pytest.mark.parametrize("device_type", NotificationDeviceType)
    def test_success(self, client: APIClient, device_type: NotificationDeviceType, snapshot: SnapshotAssertion) -> None:
        user = UserFactory.create(with_notification_settings=False)

        request_data = {
            "type": str(device_type),
            "registration_id": "token",
        }
        sanitized_request = DeviceAddRequest.model_validate(request_data)

        client.login(user)

        response = client.post(path=self.URL, data=request_data)
        response_json = response.json()

        assert response.status_code == HTTPStatus.OK, response_json
        assert response_json == snapshot

        device: GCMDevice | APNSDevice
        if device_type == NotificationDeviceType.APNS:
            device = APNSDevice.objects.get(user=user)
        elif device_type == NotificationDeviceType.FCM:
            device = GCMDevice.objects.get(user=user)
        else:
            raise NotImplementedError

        assert device.registration_id == sanitized_request.registration_id
        assert device.active is True

    @pytest.mark.parametrize("device_type", NotificationDeviceType)
    def test_reassign_and_reactivate_existing_device(
        self,
        client: APIClient,
        device_type: NotificationDeviceType,
    ) -> None:
        previous_user = UserFactory.create(with_notification_settings=False)
        current_user = UserFactory.create(with_notification_settings=False)

        if device_type == NotificationDeviceType.APNS:
            APNSDeviceFactory.create(user=previous_user, registration_id="shared_token", active=False)
        else:
            GCMDeviceFactory.create(user=previous_user, registration_id="shared_token", active=False)

        client.login(current_user)
        response = client.post(path=self.URL, data={"type": str(device_type), "registration_id": "shared_token"})

        assert response.status_code == HTTPStatus.OK, response.json()

        device: GCMDevice | APNSDevice
        if device_type == NotificationDeviceType.APNS:
            assert APNSDevice.objects.count() == 1
            device = APNSDevice.objects.get(registration_id="shared_token")
        else:
            assert GCMDevice.objects.count() == 1
            device = GCMDevice.objects.get(registration_id="shared_token")

        assert device.user_id == current_user.id
        assert device.active is True

    def test_unauthorized(self, client: APIClient, snapshot: SnapshotAssertion) -> None:
        response = client.post(path=self.URL)
        response_json = response.json()

        assert response.status_code == HTTPStatus.UNAUTHORIZED, response_json
        assert response_json == snapshot

    def test_forbidden(self, client: APIClient, snapshot: SnapshotAssertion) -> None:
        user = UserFactory.create(with_gadgets=False)
        client.login(user)

        response = client.post(path=self.URL)
        response_json = response.json()

        assert response.status_code == HTTPStatus.FORBIDDEN, response_json
        assert response_json == snapshot

    def test_user_deleted(self, client: APIClient, snapshot: SnapshotAssertion) -> None:
        user = UserFactory.create(is_deleted=True)
        client.login(user)

        response = client.post(path=self.URL)
        response_json = response.json()

        assert response.status_code == HTTPStatus.UNAUTHORIZED, response_json
        assert response_json == snapshot

    def test_invalid_device_type(self, client: APIClient) -> None:
        user = UserFactory.create()
        client.login(user)

        response = client.post(path=self.URL, data={"type": "INVALID", "registration_id": "token"})

        assert response.status_code == HTTPStatus.BAD_REQUEST
