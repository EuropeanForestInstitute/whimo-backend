from http import HTTPStatus

import pytest
from django.urls import reverse
from django.utils import timezone

from tests.factories.groups import GroupFactory, GroupMemberFactory
from tests.factories.users import UserFactory
from tests.helpers.clients import AdminClient
from whimo.db.enums.groups import GroupEventType
from whimo.db.models import Group, GroupEvent

pytestmark = [pytest.mark.django_db]


class TestGroupsAdmin:
    CHANGE_URL = "admin:db_group_change"
    CHANGELIST_URL = "admin:db_group_changelist"

    def test_change_shows_members_and_history(self, admin_client: AdminClient) -> None:
        # Arrange
        admin = UserFactory.create(superuser=True)
        member = GroupMemberFactory.create(name="Alice Admin")
        GroupEvent.objects.create(group=member.group, type=GroupEventType.CREATED, actor=member)

        admin_client.login(admin)

        # Act
        response = admin_client.get(reverse(self.CHANGE_URL, args=(member.group.pk,)))
        response_content = response.content.decode()

        # Assert
        assert response.status_code == HTTPStatus.OK, response_content
        assert member.group.code in response_content
        assert "Alice Admin" in response_content

    def test_rename(self, admin_client: AdminClient) -> None:
        # Arrange
        admin = UserFactory.create(superuser=True)
        group = GroupFactory.create(name="Old")

        admin_client.login(admin)

        # Act
        response = admin_client.post(
            reverse(self.CHANGE_URL, args=(group.pk,)),
            data={
                "name": "New",
                "members-TOTAL_FORMS": 0,
                "members-INITIAL_FORMS": 0,
                "events-TOTAL_FORMS": 0,
                "events-INITIAL_FORMS": 0,
            },
        )

        # Assert
        assert response.status_code == HTTPStatus.FOUND, response.content.decode()
        group.refresh_from_db()
        assert group.name == "New"

    @pytest.mark.parametrize(("status", "expected"), [("active", ["ACTIVE1"]), ("inactive", ["FROZEN1"])])
    def test_changelist_filters_by_status(self, admin_client: AdminClient, status: str, expected: list[str]) -> None:
        # Arrange
        admin = UserFactory.create(superuser=True)
        GroupFactory.create(code="ACTIVE1")
        GroupFactory.create(code="FROZEN1", frozen_at=timezone.now())

        admin_client.login(admin)

        # Act
        response = admin_client.get(reverse(self.CHANGELIST_URL), data={"status": status})
        response_content = response.content.decode()

        # Assert
        assert response.status_code == HTTPStatus.OK, response_content
        assert [code for code in Group.objects.values_list("code", flat=True) if code in response_content] == expected
