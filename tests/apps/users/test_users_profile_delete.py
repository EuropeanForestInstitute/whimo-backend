from http import HTTPStatus

import factory
import pytest
from django.urls import reverse
from syrupy import SnapshotAssertion

from tests.factories.groups import GroupMemberFactory
from tests.factories.users import GadgetFactory, UserFactory
from tests.helpers.clients import APIClient
from whimo.db.enums import GadgetType

pytestmark = [pytest.mark.django_db]


class TestUsersProfileDelete:
    URL = reverse("users_profile")

    def test_success(self, client: APIClient, snapshot: SnapshotAssertion) -> None:
        # Arrange
        user = UserFactory.create()
        GadgetFactory.create_batch(size=len(GadgetType), user=user, type=factory.Iterator(GadgetType))

        client.login(user)

        # Act
        response = client.delete(path=self.URL)
        response_json = response.json()

        # Assert
        assert response.status_code == HTTPStatus.OK, response_json
        assert response_json == snapshot

        user.refresh_from_db()
        assert user.is_deleted
        assert user.gadgets.count() == 0

    def test_group_member_must_leave_first(self, client: APIClient) -> None:
        # Arrange
        user = UserFactory.create()
        GroupMemberFactory.create(user=user)
        client.login(user)

        # Act
        response = client.delete(path=self.URL)
        response_json = response.json()

        # Assert
        assert response.status_code == HTTPStatus.CONFLICT, response_json
        assert response_json["code"] == "users.in_group"
        user.refresh_from_db()
        assert not user.is_deleted

    def test_user_deleted(self, client: APIClient, snapshot: SnapshotAssertion) -> None:
        # Arrange
        user = UserFactory.create(is_deleted=True)
        client.login(user)

        # Act
        response = client.delete(path=self.URL)
        response_json = response.json()

        # Assert
        assert response.status_code == HTTPStatus.UNAUTHORIZED, response_json
        assert response_json == snapshot
