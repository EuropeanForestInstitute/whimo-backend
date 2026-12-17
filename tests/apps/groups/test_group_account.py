import json
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.urls import reverse
from django.utils import timezone

from tests.factories.balances import BalanceFactory
from tests.factories.commodities import CommodityFactory
from tests.factories.groups import GroupFactory, GroupMemberFactory
from tests.factories.transactions import TransactionFactory
from tests.factories.users import UserFactory
from tests.helpers.clients import APIClient
from whimo.common.test_mode import enable_test_mode
from whimo.db.enums import TransactionAction, TransactionStatus, TransactionType
from whimo.db.enums.groups import GroupMemberStatus
from whimo.db.models import Balance, GroupMember, Transaction, User

pytestmark = [pytest.mark.django_db]

GROUP_VOLUME = 5
PERSONAL_VOLUME = 3


class TestGroupAccount:
    PRODUCER_URL = reverse("transactions_producer_create")
    DOWNSTREAM_URL = reverse("transactions_downstream_create")
    LIST_URL = reverse("transactions_list")
    BALANCES_URL = reverse("commodities_balances_list")

    def test_acting_id_without_membership(self) -> None:
        user = UserFactory.create()

        assert user.acting_id == user.id

    def test_acting_id_with_active_membership(self) -> None:
        member = GroupMemberFactory.create()

        assert member.user.acting_id == member.group.account_id

    @pytest.mark.parametrize("status", [GroupMemberStatus.INVITED, GroupMemberStatus.LEFT])
    def test_acting_id_with_inactive_membership(self, status: GroupMemberStatus) -> None:
        member = GroupMemberFactory.create(status=status)

        assert member.user.acting_id == member.user_id

    def test_producer_booked_on_group_account(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        commodity = CommodityFactory.create()
        client.login(member.user)

        response = client.post(
            path=self.PRODUCER_URL,
            data={"commodity_id": str(commodity.id), "volume": GROUP_VOLUME, "is_buying_from_farmer": True},
            format="multipart",
        )

        assert response.status_code == HTTPStatus.OK, response.json()
        transaction = Transaction.objects.get()
        assert transaction.buyer_id == member.group.account_id
        assert transaction.created_by_id == member.user_id
        assert Balance.objects.get(user=member.group.account).volume == GROUP_VOLUME
        assert not Balance.objects.filter(user=member.user).exists()

    def test_downstream_booked_on_group_account(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        recipient = UserFactory.create()
        balance = BalanceFactory.create(user=member.group.account, volume=100)
        client.login(member.user)

        response = client.post(
            path=self.DOWNSTREAM_URL,
            data={
                "commodity_id": str(balance.commodity_id),
                "harvest_season_id": str(balance.harvest_season_id),
                "volume": 10,
                "action": TransactionAction.SELLING,
                "recipient": json.dumps({"name": recipient.username}),
            },
            format="multipart",
        )

        assert response.status_code == HTTPStatus.OK, response.json()
        transaction = Transaction.objects.get()
        assert transaction.seller_id == member.group.account_id
        assert transaction.buyer_id == recipient.id
        assert transaction.created_by_id == member.user_id

    def test_members_see_the_same_transactions_and_balance(self, client: APIClient) -> None:
        group = GroupFactory.create()
        first = GroupMemberFactory.create(group=group)
        second = GroupMemberFactory.create(group=group)
        balance = BalanceFactory.create(user=group.account, volume=7)
        transaction = TransactionFactory.create(
            producer=True, buyer=group.account, created_by=first.user, commodity=balance.commodity
        )

        seen = []
        for member in (first, second):
            client.login(member.user)
            transactions = client.get(path=self.LIST_URL).json()["data"]
            balances = client.get(path=self.BALANCES_URL).json()["data"]
            seen.append(([item["id"] for item in transactions], [Decimal(str(item["volume"])) for item in balances]))

        assert seen[0] == seen[1]
        assert seen[0] == ([str(transaction.id)], [Decimal(7)])

    def test_personal_balance_untouched_and_group_data_stays_after_leaving(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        personal = BalanceFactory.create(user=member.user, volume=PERSONAL_VOLUME)
        commodity = CommodityFactory.create()
        client.login(member.user)

        client.post(
            path=self.PRODUCER_URL,
            data={"commodity_id": str(commodity.id), "volume": GROUP_VOLUME, "is_buying_from_farmer": True},
            format="multipart",
        )
        in_group = [item["volume"] for item in client.get(path=self.BALANCES_URL).json()["data"]]
        personal.refresh_from_db()

        member.status = GroupMemberStatus.LEFT
        member.left_at = timezone.now()
        member.save()
        after = [item["volume"] for item in client.get(path=self.BALANCES_URL).json()["data"]]

        assert in_group == [float(GROUP_VOLUME)]
        assert personal.volume == PERSONAL_VOLUME
        assert after == [float(PERSONAL_VOLUME)]
        transaction = Transaction.objects.get()
        assert transaction.buyer_id == member.group.account_id
        assert transaction.created_by_id == member.user_id

    def test_member_cannot_accept_what_a_member_created(self, client: APIClient) -> None:
        group = GroupFactory.create()
        creator = GroupMemberFactory.create(group=group)
        other = GroupMemberFactory.create(group=group)
        seller = UserFactory.create()
        transaction = TransactionFactory.create(
            buyer=seller,
            seller=group.account,
            seller_member=creator.user,
            created_by=creator.user,
            type=TransactionType.DOWNSTREAM,
            status=TransactionStatus.PENDING,
        )
        client.login(other.user)

        response = client.patch(
            path=reverse("transactions_status_update", args=(transaction.id,)),
            data={"status": TransactionStatus.ACCEPTED},
        )

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_group_account_is_not_a_recipient(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        user = UserFactory.create()
        balance = BalanceFactory.create(user=user, volume=100)
        client.login(user)

        response = client.post(
            path=self.DOWNSTREAM_URL,
            data={
                "commodity_id": str(balance.commodity_id),
                "harvest_season_id": str(balance.harvest_season_id),
                "volume": 10,
                "action": TransactionAction.SELLING,
                "recipient": json.dumps({"name": member.group.account.username}),
            },
            format="multipart",
        )

        assert response.status_code == HTTPStatus.NOT_FOUND, response.json()
        assert response.json()["code"] == "transactions.recipient_not_found"
        assert not Transaction.objects.exists()

    def test_group_account_does_not_exist_as_user(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        client.login(UserFactory.create())

        response = client.get(path=reverse("users_exists"), data={"username": member.group.account.username})

        assert response.status_code == HTTPStatus.OK, response.json()
        assert response.json()["data"]["exists"] is False


@pytest.mark.django_db(transaction=True, databases=["default", "test_mode"])
class TestGroupTestMode:
    TEST_MODE_CREATE_URL = "/api/v1/test/groups/"

    def test_group_created_in_test_mode_stays_in_test_mode(self, client: APIClient) -> None:
        user = UserFactory.create()
        client.login(user)

        response = client.post(self.TEST_MODE_CREATE_URL, data={"name": "Alice"}, format="json")

        assert response.status_code == HTTPStatus.CREATED, response.json()
        assert not GroupMember.objects.exists()
        assert User.objects.get(pk=user.pk).acting_id == user.id
        with enable_test_mode():
            assert GroupMember.objects.get().user_id == user.id
            assert User.objects.get(pk=user.pk).acting_id != user.id
