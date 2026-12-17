from datetime import timedelta
from http import HTTPStatus
from unittest.mock import MagicMock

import pytest
from django.urls import reverse
from django.utils import timezone
from pytest_django.fixtures import SettingsWrapper
from pytest_mock import MockerFixture

from tests.factories.commodities import CommodityFactory
from tests.factories.groups import GroupFactory, GroupMemberFactory
from tests.factories.transactions import TransactionFactory
from tests.factories.users import UserFactory
from tests.helpers.clients import APIClient
from whimo.auth.otp.schemas.requests import OTPVerifyRequest
from whimo.auth.otp.services.verify_gadget import VerifyGadgetService
from whimo.db.enums import GadgetType
from whimo.db.enums.groups import GroupEventType, GroupMemberRole, GroupMemberStatus
from whimo.db.models import Gadget, Group, GroupEvent, GroupMember, Transaction

pytestmark = [pytest.mark.django_db]

NAME = "Alice"
GROUP_NAME = "Kilimo Coop"


@pytest.fixture
def mock_invite_email(mocker: MockerFixture) -> MagicMock:
    return mocker.patch("whimo.contrib.tasks.users.send_email.delay")


def admin_member(group: Group | None = None) -> GroupMember:
    return GroupMemberFactory.create(
        group=group or GroupFactory.create(), role=GroupMemberRole.ADMIN, joined_at=timezone.now()
    )


def events(group: Group) -> list[str]:
    return list(GroupEvent.objects.filter(group=group).order_by("created_at").values_list("type", flat=True))


class TestGroupStatus:
    URL = reverse("groups_status")

    def test_personal_account(self, client: APIClient) -> None:
        client.login(UserFactory.create())

        response = client.get(self.URL)

        assert response.status_code == HTTPStatus.OK, response.json()
        assert response.json()["data"] == {
            "group": None,
            "member_id": None,
            "admin_offer": None,
            "join_request": None,
            "inactive_group": None,
            "removal": None,
            "invitations_count": 0,
        }

    def test_member_with_admin_offer_and_invitation(self, client: APIClient) -> None:
        admin = admin_member()
        member = GroupMemberFactory.create(
            group=admin.group, admin_offered_by=admin, admin_offered_at=timezone.now(), joined_at=timezone.now()
        )
        GroupMemberFactory.create(user=member.user, status=GroupMemberStatus.INVITED, invited_by=admin_member())
        client.login(member.user)

        data = client.get(self.URL).json()["data"]

        assert data["group"]["code"] == admin.group.code
        assert data["group"]["is_admin"] is False
        assert data["group"]["join_requests_count"] is None
        assert data["group"]["members_count"] == 2  # noqa: PLR2004 Magic value used in comparison
        assert data["member_id"] == str(member.id)
        assert data["admin_offer"]["offered_by"] == {"username": admin.user.username, "name": admin.name}
        assert data["invitations_count"] == 1

    def test_join_request_and_removal(self, client: APIClient) -> None:
        removed = GroupMemberFactory.create(status=GroupMemberStatus.REMOVED, left_at=timezone.now())
        request = GroupMemberFactory.create(user=removed.user, status=GroupMemberStatus.REQUESTED)
        client.login(removed.user)

        data = client.get(self.URL).json()["data"]
        assert data["join_request"]["id"] == str(request.id)
        assert data["removal"]["group"]["code"] == removed.group.code

        assert client.post(reverse("groups_removal_seen")).status_code == HTTPStatus.OK
        assert client.get(self.URL).json()["data"]["removal"] is None


class TestGroupCreate:
    URL = reverse("groups_create")

    def test_creator_becomes_admin(self, client: APIClient) -> None:
        user = UserFactory.create()
        request = GroupMemberFactory.create(user=user, status=GroupMemberStatus.REQUESTED)
        client.login(user)

        response = client.post(self.URL, data={"name": NAME, "group_name": GROUP_NAME}, format="json")

        assert response.status_code == HTTPStatus.CREATED, response.json()
        member = GroupMember.objects.get(user=user, status=GroupMemberStatus.ACTIVE)
        assert member.role == GroupMemberRole.ADMIN
        assert member.name == NAME
        assert member.group.name == GROUP_NAME
        assert member.group.account.is_group
        assert response.json()["data"]["code"] == member.group.code
        assert response.json()["data"]["is_admin"] is True
        assert user.acting_id == member.group.account_id
        assert events(member.group) == [GroupEventType.CREATED]
        request.refresh_from_db()
        assert request.status == GroupMemberStatus.CANCELLED

    def test_member_cannot_create_second_group(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        client.login(member.user)

        response = client.post(self.URL, data={"name": NAME}, format="json")

        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["code"] == "groups.already_member"

    def test_name_is_required(self, client: APIClient) -> None:
        client.login(UserFactory.create())

        response = client.post(self.URL, data={}, format="json")

        assert response.status_code == HTTPStatus.BAD_REQUEST


class TestGroupJoinRequest:
    URL = reverse("groups_join_request")

    def test_request_is_accepted(self, client: APIClient) -> None:
        admin = admin_member()
        applicant = UserFactory.create()
        client.login(applicant)

        response = client.post(self.URL, data={"code": admin.group.code.lower(), "name": NAME}, format="json")

        assert response.status_code == HTTPStatus.CREATED, response.json()
        request = GroupMember.objects.get(user=applicant)
        assert request.status == GroupMemberStatus.REQUESTED
        assert response.json()["data"]["group"] == {"code": admin.group.code, "name": None}

        client.login(admin.user)
        listed = client.get(reverse("groups_requests_list")).json()["data"]
        assert [(item["id"], item["is_seen"]) for item in listed] == [(str(request.id), False)]
        detail = client.get(reverse("groups_request_detail", args=(request.id,))).json()["data"]
        assert detail["email"] == applicant.gadgets.get(type=GadgetType.EMAIL).identifier
        assert client.get(reverse("groups_detail")).json()["data"]["unseen_join_requests_count"] == 0

        response = client.patch(
            reverse("groups_request_status_update", args=(request.id,)), data={"status": "accepted"}, format="json"
        )

        assert response.status_code == HTTPStatus.OK, response.json()
        request.refresh_from_db()
        assert request.status == GroupMemberStatus.ACTIVE
        assert applicant.acting_id == admin.group.account_id
        assert events(admin.group) == [GroupEventType.JOINED]

    def test_cancelled_request_is_no_longer_available(self, client: APIClient) -> None:
        admin = admin_member()
        request = GroupMemberFactory.create(group=admin.group, status=GroupMemberStatus.REQUESTED)
        client.login(request.user)
        assert client.delete(self.URL).status_code == HTTPStatus.OK

        client.login(admin.user)
        detail = client.get(reverse("groups_request_detail", args=(request.id,))).json()["data"]
        response = client.patch(
            reverse("groups_request_status_update", args=(request.id,)), data={"status": "accepted"}, format="json"
        )

        assert detail["is_available"] is False
        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["code"] == "groups.no_longer_available"

    def test_second_pending_request_is_refused(self, client: APIClient) -> None:
        request = GroupMemberFactory.create(status=GroupMemberStatus.REQUESTED)
        client.login(request.user)

        response = client.post(self.URL, data={"code": GroupFactory.create().code, "name": NAME}, format="json")

        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["code"] == "groups.request_pending"

    @pytest.mark.parametrize("status", [GroupMemberStatus.ACTIVE, GroupMemberStatus.REQUESTED])
    def test_name_used_in_the_group_is_refused(self, client: APIClient, status: GroupMemberStatus) -> None:
        admin = admin_member()
        GroupMemberFactory.create(group=admin.group, name="Pavel Pushkarev", status=status)
        client.login(UserFactory.create())

        response = client.post(self.URL, data={"code": admin.group.code, "name": " pavel  PUSHKAREV "}, format="json")

        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["code"] == "groups.name_taken"

    @pytest.mark.parametrize(
        "status", [GroupMemberStatus.CANCELLED, GroupMemberStatus.DECLINED, GroupMemberStatus.LEFT]
    )
    def test_name_is_free_again(self, client: APIClient, status: GroupMemberStatus) -> None:
        admin = admin_member()
        GroupMemberFactory.create(group=admin.group, name=NAME, status=status)
        GroupMemberFactory.create(name=NAME)
        client.login(UserFactory.create())

        response = client.post(self.URL, data={"code": admin.group.code, "name": NAME}, format="json")

        assert response.status_code == HTTPStatus.CREATED, response.json()

    def test_unknown_and_inactive_codes_answer_the_same(self, client: APIClient) -> None:
        frozen = GroupFactory.create(frozen_at=timezone.now())
        client.login(UserFactory.create())

        unknown = client.post(self.URL, data={"code": "NOPE", "name": NAME}, format="json")
        inactive = client.post(self.URL, data={"code": frozen.code, "name": NAME}, format="json")

        assert unknown.status_code == inactive.status_code == HTTPStatus.NOT_FOUND
        assert unknown.json() == inactive.json()

    def test_resend_is_not_limited(self, client: APIClient) -> None:
        request = GroupMemberFactory.create(status=GroupMemberStatus.REQUESTED)
        client.login(request.user)
        url = reverse("groups_join_request_resend")

        assert client.post(url).status_code == HTTPStatus.OK
        assert client.post(url).status_code == HTTPStatus.OK

    def test_plain_member_cannot_decide_requests(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        request = GroupMemberFactory.create(group=member.group, status=GroupMemberStatus.REQUESTED)
        client.login(member.user)

        response = client.patch(
            reverse("groups_request_status_update", args=(request.id,)), data={"status": "accepted"}, format="json"
        )

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()["code"] == "groups.admin_required"

    def test_accept_is_refused_when_applicant_joined_elsewhere(self, client: APIClient) -> None:
        admin = admin_member()
        request = GroupMemberFactory.create(group=admin.group, status=GroupMemberStatus.REQUESTED)
        GroupMemberFactory.create(user=request.user)
        client.login(admin.user)

        response = client.patch(
            reverse("groups_request_status_update", args=(request.id,)), data={"status": "accepted"}, format="json"
        )

        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["code"] == "groups.already_member"


class TestGroupInvite:
    URL = reverse("groups_invite")

    def test_invite_by_user_id_and_accept(self, client: APIClient) -> None:
        admin = admin_member()
        invitee = UserFactory.create()
        other = GroupMemberFactory.create(user=invitee, status=GroupMemberStatus.INVITED, invited_by=admin_member())
        client.login(admin.user)

        response = client.post(self.URL, data={"identifier": invitee.username}, format="json")

        assert response.status_code == HTTPStatus.CREATED, response.json()
        assert response.json()["data"]["username"] == invitee.username
        invitation = GroupMember.objects.get(group=admin.group, user=invitee)

        client.login(invitee)
        listed = client.get(reverse("groups_invitations_list")).json()["data"]
        assert {item["id"] for item in listed} == {str(invitation.id), str(other.id)}
        response = client.patch(
            reverse("groups_invitation_status_update", args=(invitation.id,)),
            data={"status": "accepted", "name": NAME},
            format="json",
        )

        assert response.status_code == HTTPStatus.OK, response.json()
        assert response.json()["data"]["code"] == admin.group.code
        invitation.refresh_from_db()
        assert invitation.status == GroupMemberStatus.ACTIVE
        assert invitation.name == NAME
        other.refresh_from_db()
        assert other.status == GroupMemberStatus.INVITED
        listed = client.get(reverse("groups_invitations_list")).json()["data"]
        assert [(item["can_accept"], item["blocked_reason"]) for item in listed] == [(False, "in_group")]
        assert events(admin.group) == [GroupEventType.JOINED]

        client.post(reverse("groups_leave"))

        listed = client.get(reverse("groups_invitations_list")).json()["data"]
        assert [(item["id"], item["can_accept"]) for item in listed] == [(str(other.id), True)]

    def test_accept_with_a_taken_name_keeps_the_invitation(self, client: APIClient) -> None:
        admin = admin_member()
        invitation = GroupMemberFactory.create(group=admin.group, status=GroupMemberStatus.INVITED, invited_by=admin)
        client.login(invitation.user)
        url = reverse("groups_invitation_status_update", args=(invitation.id,))

        taken = client.patch(url, data={"status": "accepted", "name": admin.name.upper()}, format="json")

        assert taken.status_code == HTTPStatus.CONFLICT
        assert taken.json()["code"] == "groups.name_taken"
        invitation.refresh_from_db()
        assert invitation.status == GroupMemberStatus.INVITED

        response = client.patch(url, data={"status": "accepted", "name": NAME}, format="json")

        assert response.status_code == HTTPStatus.OK, response.json()

    def test_member_of_another_group_still_gets_the_invitation(self, client: APIClient) -> None:
        admin = admin_member()
        invitee = GroupMemberFactory.create()
        client.login(admin.user)

        response = client.post(self.URL, data={"identifier": invitee.user.username}, format="json")
        assert response.status_code == HTTPStatus.CREATED, response.json()

        client.login(invitee.user)
        invitation = client.get(reverse("groups_invitations_list")).json()["data"][0]
        accept = client.patch(
            reverse("groups_invitation_status_update", args=(invitation["id"],)),
            data={"status": "accepted", "name": NAME},
            format="json",
        )

        assert (invitation["can_accept"], invitation["blocked_reason"]) == (False, "in_group")
        assert accept.status_code == HTTPStatus.CONFLICT

    def test_decline(self, client: APIClient) -> None:
        invitation = GroupMemberFactory.create(status=GroupMemberStatus.INVITED, invited_by=admin_member())
        client.login(invitation.user)

        response = client.patch(
            reverse("groups_invitation_status_update", args=(invitation.id,)),
            data={"status": "rejected"},
            format="json",
        )

        assert response.status_code == HTTPStatus.OK, response.json()
        assert response.json()["data"] is None
        invitation.refresh_from_db()
        assert invitation.status == GroupMemberStatus.DECLINED
        detail = client.get(reverse("groups_invitation_detail", args=(invitation.id,))).json()["data"]
        assert detail["blocked_reason"] == "no_longer_available"

    def test_unknown_user_id(self, client: APIClient) -> None:
        client.login(admin_member().user)

        response = client.post(self.URL, data={"identifier": "nope"}, format="json")

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert response.json()["code"] == "groups.user_not_found"

    def test_invalid_email(self, client: APIClient) -> None:
        client.login(admin_member().user)

        response = client.post(self.URL, data={"identifier": "nope@"}, format="json")

        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert response.json()["code"] == "groups.invalid_identifier"

    def test_unknown_email_is_attached_on_verification(
        self, client: APIClient, mock_invite_email: MagicMock, settings: SettingsWrapper
    ) -> None:
        settings.OTP_MOCK_CODE = "000000"
        admin = admin_member()
        client.login(admin.user)
        email = "new@example.com"

        response = client.post(self.URL, data={"identifier": email}, format="json")

        assert response.status_code == HTTPStatus.CREATED, response.json()
        assert response.json()["data"]["invited_contact"] == email
        assert response.json()["data"]["user_id"] is None
        mock_invite_email.assert_called_once()

        user = UserFactory.create(with_gadgets=False)
        Gadget.objects.create(user=user, type=GadgetType.EMAIL, identifier=email, is_verified=False)
        VerifyGadgetService.verify_otp_code(OTPVerifyRequest(identifier=email, code="000000"))

        invitation = GroupMember.objects.get(group=admin.group, status=GroupMemberStatus.INVITED)
        assert invitation.user_id == user.id
        client.login(user)
        members = client.get(reverse("groups_invitations_list")).json()["data"]
        assert [item["id"] for item in members] == [str(invitation.id)]

    def test_email_of_existing_user_hides_the_account(self, client: APIClient) -> None:
        admin = admin_member()
        invitee = UserFactory.create()
        client.login(admin.user)

        email = invitee.gadgets.get(type=GadgetType.EMAIL).identifier
        response = client.post(self.URL, data={"identifier": email}, format="json")

        assert response.status_code == HTTPStatus.CREATED, response.json()
        assert GroupMember.objects.get(group=admin.group, status=GroupMemberStatus.INVITED).user_id == invitee.id
        assert response.json()["data"]["user_id"] is None
        assert response.json()["data"]["username"] is None

    def test_cannot_invite_twice(self, client: APIClient) -> None:
        admin = admin_member()
        invitee = UserFactory.create()
        client.login(admin.user)

        client.post(self.URL, data={"identifier": invitee.username}, format="json")
        response = client.post(self.URL, data={"identifier": invitee.username}, format="json")

        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["code"] == "groups.user_already_member"

    def test_plain_member_cannot_invite(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        client.login(member.user)

        response = client.post(self.URL, data={"identifier": UserFactory.create().username}, format="json")

        assert response.status_code == HTTPStatus.FORBIDDEN


class TestGroupPage:
    def test_group_page_members_and_history(self, client: APIClient) -> None:
        admin = admin_member()
        member = GroupMemberFactory.create(group=admin.group, joined_at=timezone.now())
        GroupMemberFactory.create(group=admin.group, status=GroupMemberStatus.LEFT, left_at=timezone.now())
        GroupMemberFactory.create(
            group=admin.group,
            user=None,
            invited_contact="x@example.com",
            status=GroupMemberStatus.INVITED,
            invited_by=admin,
        )
        client.login(member.user)

        group = client.get(reverse("groups_detail")).json()["data"]
        active = client.get(reverse("groups_members_list")).json()["data"]
        invited = client.get(reverse("groups_members_list"), data={"status": "invited"}).json()["data"]
        former = client.get(reverse("groups_members_list"), data={"status": "former"}).json()["data"]

        assert group["members_count"] == 2  # noqa: PLR2004 Magic value used in comparison
        assert group["invitations_count"] == 1
        assert [item["id"] for item in active] == [str(admin.id), str(member.id)]
        assert active[0]["user_id"] == str(admin.user_id)
        assert invited[0]["invited_contact"] is None
        assert len(former) == 1

    def test_member_profile(self, client: APIClient) -> None:
        admin = admin_member()
        member = GroupMemberFactory.create(group=admin.group, joined_at=timezone.now())
        TransactionFactory.create(producer=True, buyer=admin.group.account, created_by=member.user)
        client.login(admin.user)

        data = client.get(reverse("groups_member_detail", args=(member.id,))).json()["data"]

        assert data["user_id"] == str(member.user_id)
        assert data["email"] == member.user.gadgets.get(type=GadgetType.EMAIL).identifier
        assert data["transactions_count"] == 1

    def test_member_of_another_group_is_hidden(self, client: APIClient) -> None:
        stranger = GroupMemberFactory.create()
        client.login(admin_member().user)

        response = client.get(reverse("groups_member_detail", args=(stranger.id,)))

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert response.json()["code"] == "groups.not_found"

    def test_non_member_has_no_group_page(self, client: APIClient) -> None:
        client.login(UserFactory.create())

        response = client.get(reverse("groups_detail"))

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()["code"] == "groups.not_member"

    def test_admin_renames_group(self, client: APIClient) -> None:
        admin = admin_member()
        client.login(admin.user)

        response = client.patch(reverse("groups_detail"), data={"group_name": GROUP_NAME}, format="json")

        assert response.status_code == HTTPStatus.OK, response.json()
        assert response.json()["data"]["name"] == GROUP_NAME
        history = client.get(reverse("groups_history")).json()["data"]
        assert [(item["type"], item["group_name"]) for item in history] == [(GroupEventType.RENAMED, GROUP_NAME)]


class TestGroupManagement:
    def test_admin_offer_is_accepted(self, client: APIClient) -> None:
        admin = admin_member()
        member = GroupMemberFactory.create(group=admin.group, joined_at=timezone.now())
        client.login(admin.user)

        response = client.post(reverse("groups_member_admin", args=(member.id,)))
        again = client.post(reverse("groups_member_admin", args=(member.id,)))

        assert response.status_code == HTTPStatus.OK, response.json()
        assert again.json()["code"] == "groups.offer_pending"
        member.refresh_from_db()
        assert member.role == GroupMemberRole.MEMBER

        client.login(member.user)
        offer = client.get(reverse("groups_admin_offer")).json()["data"]
        response = client.patch(reverse("groups_admin_offer_status_update"), data={"status": "accepted"}, format="json")

        assert offer["offered_by"]["username"] == admin.user.username
        assert response.status_code == HTTPStatus.OK, response.json()
        assert response.json()["data"]["is_admin"] is True
        assert client.get(reverse("groups_admin_offer")).status_code == HTTPStatus.NOT_FOUND
        admin.refresh_from_db()
        assert admin.role == GroupMemberRole.ADMIN
        event = GroupEvent.objects.get(group=admin.group)
        assert (event.type, event.actor_id, event.member_id) == (GroupEventType.MADE_ADMIN, admin.id, member.id)

    def test_accepted_admin_offer_keeps_other_offers(self, client: APIClient) -> None:
        admin = admin_member()
        member, other = GroupMemberFactory.create_batch(
            2, group=admin.group, admin_offered_by=admin, admin_offered_at=timezone.now()
        )

        for user in (member.user, other.user):
            client.login(user)
            response = client.patch(
                reverse("groups_admin_offer_status_update"), data={"status": "accepted"}, format="json"
            )
            assert response.status_code == HTTPStatus.OK, response.json()

        admins = GroupMember.objects.filter(group=admin.group, role=GroupMemberRole.ADMIN)
        assert set(admins) == {admin, member, other}

    def test_admin_offer_is_declined(self, client: APIClient) -> None:
        admin = admin_member()
        member = GroupMemberFactory.create(group=admin.group, admin_offered_by=admin, admin_offered_at=timezone.now())
        client.login(member.user)

        response = client.patch(reverse("groups_admin_offer_status_update"), data={"status": "rejected"}, format="json")

        assert response.status_code == HTTPStatus.OK, response.json()
        member.refresh_from_db()
        assert (member.role, member.admin_offered_at) == (GroupMemberRole.MEMBER, None)

    def test_already_admin(self, client: APIClient) -> None:
        admin = admin_member()
        other = admin_member(admin.group)
        client.login(admin.user)

        response = client.post(reverse("groups_member_admin", args=(other.id,)))

        assert response.json()["code"] == "groups.already_admin"

    def test_remove(self, client: APIClient) -> None:
        admin = admin_member()
        member = GroupMemberFactory.create(group=admin.group)
        client.login(admin.user)

        response = client.delete(reverse("groups_member_detail", args=(member.id,)))

        assert response.status_code == HTTPStatus.OK, response.json()
        member.refresh_from_db()
        assert member.status == GroupMemberStatus.REMOVED
        assert events(admin.group) == [GroupEventType.REMOVED]

    def test_admin_cannot_remove_admin(self, client: APIClient) -> None:
        admin = admin_member()
        other = admin_member(admin.group)
        client.login(admin.user)

        response = client.delete(reverse("groups_member_detail", args=(other.id,)))

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()["code"] == "groups.cannot_remove_admin"
        other.refresh_from_db()
        assert other.status == GroupMemberStatus.ACTIVE
        assert events(admin.group) == []

    def test_admin_cannot_remove_self(self, client: APIClient) -> None:
        admin = admin_member()
        client.login(admin.user)

        response = client.delete(reverse("groups_member_detail", args=(admin.id,)))

        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert response.json()["code"] == "groups.cannot_remove_self"

    def test_sole_admin_cannot_leave_before_handing_over(self, client: APIClient) -> None:
        admin = admin_member()
        GroupMemberFactory.create(group=admin.group)
        client.login(admin.user)

        response = client.post(reverse("groups_leave"))

        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["code"] == "groups.last_admin"

    def test_admin_leaves_while_another_admin_remains(self, client: APIClient) -> None:
        admin = admin_member()
        admin_member(admin.group)
        GroupMemberFactory.create(group=admin.group)
        client.login(admin.user)

        response = client.post(reverse("groups_leave"))

        assert response.status_code == HTTPStatus.OK, response.json()
        admin.refresh_from_db()
        assert admin.status == GroupMemberStatus.LEFT
        assert admin.group.frozen_at is None
        assert events(admin.group) == [GroupEventType.LEFT]

    def test_plain_member_leaves(self, client: APIClient) -> None:
        admin = admin_member()
        member = GroupMemberFactory.create(group=admin.group)
        client.login(member.user)

        response = client.post(reverse("groups_leave"))

        assert response.status_code == HTTPStatus.OK, response.json()
        assert response.json()["data"] is None
        assert member.user.acting_id == member.user_id
        assert events(admin.group) == [GroupEventType.LEFT]

    def test_last_member_leaving_makes_group_inactive(self, client: APIClient) -> None:
        admin = admin_member()
        client.login(admin.user)

        response = client.post(reverse("groups_leave"))

        assert response.status_code == HTTPStatus.OK, response.json()
        admin.group.refresh_from_db()
        assert admin.group.frozen_at is not None
        assert response.json()["data"]["group"]["code"] == admin.group.code
        status = client.get(reverse("groups_status")).json()["data"]
        assert status["inactive_group"]["group"]["code"] == admin.group.code


class TestGroupRestore:
    URL = reverse("groups_restore")

    @staticmethod
    def frozen_member(days_ago: int = 1) -> GroupMember:
        left_at = timezone.now() - timedelta(days=days_ago)
        group = GroupFactory.create(frozen_at=left_at)
        return GroupMemberFactory.create(
            group=group,
            role=GroupMemberRole.ADMIN,
            status=GroupMemberStatus.LEFT,
            joined_at=left_at - timedelta(days=1),
            left_at=left_at,
        )

    def test_restore_within_window(self, client: APIClient) -> None:
        member = self.frozen_member()
        client.login(member.user)

        response = client.post(self.URL)

        assert response.status_code == HTTPStatus.OK, response.json()
        assert response.json()["data"]["status"] == "active"
        member.refresh_from_db()
        assert member.status == GroupMemberStatus.ACTIVE
        assert member.user.acting_id == member.group.account_id

        response = client.post(
            reverse("transactions_producer_create"),
            data={
                "commodity_id": str(CommodityFactory.create().id),
                "volume": 10,
                "is_buying_from_farmer": True,
                "client_created_at": (timezone.now() - timedelta(hours=1)).isoformat(),
            },
            format="multipart",
        )

        assert response.status_code == HTTPStatus.OK, response.json()
        assert Transaction.objects.get().buyer_id == member.user_id

    def test_inactive_history_within_window(self, client: APIClient) -> None:
        member = self.frozen_member()
        GroupEvent.objects.create(group=member.group, type=GroupEventType.LEFT, actor=member)
        client.login(member.user)

        response = client.get(reverse("groups_inactive_history"))

        assert response.status_code == HTTPStatus.OK, response.json()
        assert [item["type"] for item in response.json()["data"]] == [GroupEventType.LEFT]
        assert client.get(reverse("groups_history")).json()["code"] == "groups.not_member"

    def test_inactive_history_refused_after_window(self, client: APIClient) -> None:
        member = self.frozen_member(days_ago=11)
        client.login(member.user)

        response = client.get(reverse("groups_inactive_history"))

        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["code"] == "groups.restore_unavailable"

    def test_restore_refused_after_window(self, client: APIClient) -> None:
        member = self.frozen_member(days_ago=11)
        client.login(member.user)

        response = client.post(self.URL)

        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["code"] == "groups.restore_unavailable"

    def test_restore_refused_after_joining_another_group(self, client: APIClient) -> None:
        member = self.frozen_member()
        GroupMemberFactory.create(user=member.user, status=GroupMemberStatus.LEFT, joined_at=timezone.now())
        client.login(member.user)

        response = client.post(self.URL)

        assert response.status_code == HTTPStatus.CONFLICT
