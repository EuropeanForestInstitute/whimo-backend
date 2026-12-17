import json
from http import HTTPStatus
from unittest.mock import MagicMock

import pytest
from django.urls import reverse
from django.utils import timezone
from pytest_mock import MockerFixture

from tests.factories.balances import BalanceFactory
from tests.factories.groups import GroupMemberFactory
from tests.factories.notifications import NotificationFactory
from tests.factories.users import UserFactory
from tests.helpers.clients import APIClient
from whimo.db.enums import TransactionAction
from whimo.db.enums.groups import GroupMemberRole, GroupMemberStatus
from whimo.db.enums.notifications import NotificationType
from whimo.db.models import GroupMember, Notification, NotificationSettings, User

pytestmark = [pytest.mark.django_db]

NAME = "Alice"


@pytest.fixture(autouse=True)
def mock_push(mocker: MockerFixture) -> MagicMock:
    return mocker.patch("whimo.groups.services.groups.NotificationsPushService.send_push")


def admin_member() -> GroupMember:
    return GroupMemberFactory.create(role=GroupMemberRole.ADMIN, joined_at=timezone.now())


def received(user: User, notification_type: NotificationType) -> list[Notification]:
    return list(Notification.objects.filter(received_by=user, type=notification_type))


class TestGroupNotifications:
    def test_join_request_reaches_admins_only(self, client: APIClient, mock_push: MagicMock) -> None:
        admin = admin_member()
        other_admin = GroupMemberFactory.create(group=admin.group, role=GroupMemberRole.ADMIN)
        member = GroupMemberFactory.create(group=admin.group)
        applicant = UserFactory.create()
        client.login(applicant)
        url = reverse("groups_join_request")
        body = {"code": admin.group.code, "name": NAME}

        client.post(url, data=body, format="json")
        client.post(url, data=body, format="json")

        for user in (admin.user, other_admin.user):
            [notification] = received(user, NotificationType.GROUP_JOIN_REQUESTED)
            assert notification.created_by_id == applicant.id
            assert notification.group_id == admin.group.id
            assert notification.data == {
                "group_code": admin.group.code,
                "group_name": None,
                "member_id": str(GroupMember.objects.get(user=applicant).id),
            }
        assert not received(member.user, NotificationType.GROUP_JOIN_REQUESTED)
        assert mock_push.call_count == 1

    @pytest.mark.parametrize(
        ("decision", "notification_type", "in_group"),
        [
            ("accepted", NotificationType.GROUP_JOIN_ACCEPTED, True),
            ("rejected", NotificationType.GROUP_JOIN_REJECTED, False),
        ],
    )
    def test_decision_reaches_applicant(
        self, client: APIClient, decision: str, notification_type: NotificationType, in_group: bool
    ) -> None:
        admin = admin_member()
        request = GroupMemberFactory.create(group=admin.group, status=GroupMemberStatus.REQUESTED)
        client.login(admin.user)

        response = client.patch(
            reverse("groups_request_status_update", args=(request.id,)), data={"status": decision}, format="json"
        )

        assert response.status_code == HTTPStatus.OK, response.json()
        [notification] = received(request.user, notification_type)
        assert notification.created_by_id == admin.user_id
        assert notification.group_id == (admin.group.id if in_group else None)
        assert Notification.objects.count() == 1

    def test_invite_reaches_invitee(self, client: APIClient) -> None:
        admin = admin_member()
        invitee = UserFactory.create()
        client.login(admin.user)
        url = reverse("groups_invite")

        client.post(url, data={"identifier": invitee.username}, format="json")
        client.post(url, data={"identifier": invitee.username}, format="json")

        [notification] = received(invitee, NotificationType.GROUP_INVITED)
        assert notification.created_by_id == admin.user_id
        assert notification.group_id is None
        assert Notification.objects.count() == 1

    def test_remove_and_make_admin_reach_the_member(self, client: APIClient) -> None:
        admin = admin_member()
        promoted = GroupMemberFactory.create(group=admin.group)
        removed = GroupMemberFactory.create(group=admin.group)
        client.login(admin.user)

        client.post(reverse("groups_member_admin", args=(promoted.id,)))
        client.post(reverse("groups_member_admin", args=(promoted.id,)))
        client.delete(reverse("groups_member_detail", args=(removed.id,)))

        [offered] = received(promoted.user, NotificationType.GROUP_ADMIN_OFFERED)
        [removal] = received(removed.user, NotificationType.GROUP_REMOVED)
        assert offered.group_id == admin.group.id
        assert removal.group_id is None
        assert Notification.objects.count() == 2  # noqa: PLR2004

    def test_group_becoming_inactive_reaches_last_member(self, client: APIClient) -> None:
        member = GroupMemberFactory.create(role=GroupMemberRole.ADMIN)
        other = GroupMemberFactory.create(group=member.group)
        client.login(other.user)
        client.post(reverse("groups_leave"))
        assert not Notification.objects.exists()
        client.login(member.user)

        response = client.post(reverse("groups_leave"))

        assert response.status_code == HTTPStatus.OK
        [notification] = received(member.user, NotificationType.GROUP_INACTIVE)
        assert notification.group_id is None
        assert Notification.objects.count() == 1

    def test_member_sees_the_transaction_from_the_group_side(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        seller = UserFactory.create()
        balance = BalanceFactory.create(user=seller, volume=100)
        client.login(seller)

        response = client.post(
            path=reverse("transactions_downstream_create"),
            data={
                "commodity_id": str(balance.commodity_id),
                "harvest_season_id": str(balance.harvest_season_id),
                "volume": 10,
                "action": TransactionAction.SELLING,
                "recipient": json.dumps({"name": member.user.username}),
            },
            format="multipart",
        )

        assert response.status_code == HTTPStatus.OK, response.json()
        [notification] = received(member.user, NotificationType.TRANSACTION_PENDING)
        assert notification.group_id == member.group.id
        transaction = (notification.data or {})["transaction"]
        assert transaction["action"] == TransactionAction.BUYING
        assert transaction["buyer_group"]["code"] == member.group.code

    def test_new_users_get_settings_for_group_types(self) -> None:
        user = UserFactory.create()

        enabled = NotificationSettings.objects.filter(user=user, is_enabled=True).values_list("type", flat=True)

        assert {item for item in NotificationType if item.startswith("group_")} <= set(enabled)

    def test_list_splits_group_and_personal_notifications(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        personal = NotificationFactory.create(received_by=member.user)
        group = NotificationFactory.create(received_by=member.user, group=member.group)
        NotificationFactory.create(group=member.group)
        client.login(member.user)
        url = reverse("notifications_list")

        personal_response = client.get(url)
        group_response = client.get(url, data={"group_id": str(member.group.id)})

        assert [item["id"] for item in personal_response.json()["data"]] == [str(personal.id)]
        assert [item["id"] for item in group_response.json()["data"]] == [str(group.id)]
        assert group_response.json()["data"][0]["group_id"] == str(member.group.id)
