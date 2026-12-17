import csv
import io
import json
from datetime import datetime, timedelta
from decimal import Decimal
from http import HTTPStatus
from io import BufferedReader
from typing import Any
from unittest.mock import MagicMock

import pytest
from django.urls import reverse
from django.utils import timezone

from tests.factories.balances import BalanceFactory
from tests.factories.commodities import CommodityFactory
from tests.factories.conversions import ConversionInputFactory, ConversionOutputFactory, ConversionRecipeFactory
from tests.factories.groups import GroupFactory, GroupMemberFactory
from tests.factories.harvest_seasons import HarvestSeasonFactory
from tests.factories.transactions import TransactionFactory
from tests.factories.users import UserFactory
from tests.helpers.clients import APIClient
from whimo.db.enums import TransactionAction, TransactionLocation, TransactionStatus, TransactionType
from whimo.db.enums.groups import GroupMemberRole, GroupMemberStatus
from whimo.db.enums.notifications import NotificationType
from whimo.db.models import Balance, GroupMember, Notification, Transaction, User

pytestmark = [pytest.mark.django_db]

VOLUME = 10
STOCK = 100


class TestGroupAddressedTransactions:
    DOWNSTREAM_URL = reverse("transactions_downstream_create")
    LIST_URL = reverse("transactions_list")
    CSV_URL = reverse("transactions_list_csv_download")

    @staticmethod
    def _update_url(transaction: Transaction) -> str:
        return reverse("transactions_status_update", args=(transaction.id,))

    def _request_to(self, client: APIClient, member_user: User, seller_balance: Balance) -> None:
        response = client.post(
            path=self.DOWNSTREAM_URL,
            data={
                "commodity_id": str(seller_balance.commodity_id),
                "harvest_season_id": str(seller_balance.harvest_season_id),
                "volume": VOLUME,
                "action": TransactionAction.SELLING,
                "recipient": json.dumps({"name": member_user.username}),
            },
            format="multipart",
        )
        assert response.status_code == HTTPStatus.OK, response.json()

    def test_request_is_booked_on_group_account_and_addressed_to_member(self, client: APIClient) -> None:
        seller = UserFactory.create()
        member = GroupMemberFactory.create()
        balance = BalanceFactory.create(user=seller, volume=STOCK)
        client.login(seller)

        self._request_to(client, member.user, balance)

        transaction = Transaction.objects.get()
        assert transaction.buyer_id == member.group.account_id
        assert transaction.buyer_member_id == member.user_id
        notification = Notification.objects.get(type=NotificationType.TRANSACTION_PENDING)
        assert notification.received_by_id == member.user_id

    def test_user_without_group_behaves_as_before(self, client: APIClient) -> None:
        seller = UserFactory.create()
        buyer = UserFactory.create()
        balance = BalanceFactory.create(user=seller, volume=STOCK)
        client.login(seller)

        self._request_to(client, buyer, balance)

        transaction = Transaction.objects.get()
        assert transaction.buyer_id == buyer.id
        assert transaction.buyer_member_id is None

    def test_request_to_own_group_member_is_a_conflict(self, client: APIClient) -> None:
        group = GroupFactory.create()
        sender = GroupMemberFactory.create(group=group)
        addressed = GroupMemberFactory.create(group=group)
        balance = BalanceFactory.create(user=group.account, volume=STOCK)
        client.login(sender.user)

        response = client.post(
            path=self.DOWNSTREAM_URL,
            data={
                "commodity_id": str(balance.commodity_id),
                "harvest_season_id": str(balance.harvest_season_id),
                "volume": VOLUME,
                "action": TransactionAction.SELLING,
                "recipient": json.dumps({"name": addressed.user.username}),
            },
            format="multipart",
        )

        assert response.status_code == HTTPStatus.CONFLICT
        assert not Transaction.objects.exists()

    def test_addressed_member_accepts_into_group_balance(self, client: APIClient) -> None:
        group = GroupFactory.create()
        addressed = GroupMemberFactory.create(group=group)
        personal = BalanceFactory.create(user=addressed.user, volume=3)
        seller = UserFactory.create()
        balance = BalanceFactory.create(user=seller, volume=STOCK)
        TransactionFactory.create(producer=True, buyer=seller, commodity=balance.commodity)
        transaction = TransactionFactory.create(
            seller=seller,
            buyer=group.account,
            created_by=seller,
            buyer_member=addressed.user,
            commodity=balance.commodity,
            harvest_season=balance.harvest_season,
            volume=VOLUME,
            type=TransactionType.DOWNSTREAM,
            status=TransactionStatus.PENDING,
        )
        client.login(addressed.user)

        response = client.patch(path=self._update_url(transaction), data={"status": TransactionStatus.ACCEPTED})

        assert response.status_code == HTTPStatus.OK, response.json()
        group_balance = Balance.objects.get(user=group.account, commodity=balance.commodity)
        personal.refresh_from_db()
        assert group_balance.volume == VOLUME
        assert personal.volume == Decimal(3)

    @pytest.mark.parametrize("status", [TransactionStatus.ACCEPTED, TransactionStatus.REJECTED])
    def test_other_member_sees_it_but_cannot_decide(self, client: APIClient, status: TransactionStatus) -> None:
        group = GroupFactory.create()
        addressed = GroupMemberFactory.create(group=group)
        other = GroupMemberFactory.create(group=group)
        seller = UserFactory.create()
        transaction = TransactionFactory.create(
            seller=seller,
            buyer=group.account,
            created_by=seller,
            buyer_member=addressed.user,
            type=TransactionType.DOWNSTREAM,
            status=TransactionStatus.PENDING,
        )
        client.login(other.user)

        listed = [item["id"] for item in client.get(path=self.LIST_URL).json()["data"]]
        response = client.patch(path=self._update_url(transaction), data={"status": status})

        assert listed == [str(transaction.id)]
        assert response.status_code == HTTPStatus.NOT_FOUND
        transaction.refresh_from_db()
        assert transaction.status == TransactionStatus.PENDING

    def test_registering_side_can_still_reject_own_request_to_a_member(self, client: APIClient) -> None:
        group = GroupFactory.create()
        sender = GroupMemberFactory.create(group=group)
        addressed = GroupMemberFactory.create()
        transaction = TransactionFactory.create(
            seller=group.account,
            buyer=addressed.group.account,
            created_by=sender.user,
            seller_member=sender.user,
            buyer_member=addressed.user,
            type=TransactionType.DOWNSTREAM,
            status=TransactionStatus.PENDING,
        )
        client.login(sender.user)

        response = client.patch(path=self._update_url(transaction), data={"status": TransactionStatus.REJECTED})

        assert response.status_code == HTTPStatus.OK, response.json()

    def test_list_filters_by_several_members_and_exposes_created_by(self, client: APIClient) -> None:
        group = GroupFactory.create()
        first = GroupMemberFactory.create(group=group)
        second = GroupMemberFactory.create(group=group)
        third = GroupMemberFactory.create(group=group)
        rows = {
            member.user_id: TransactionFactory.create(producer=True, buyer=group.account, created_by=member.user)
            for member in (first, second, third)
        }
        client.login(third.user)

        response = client.get(path=self.LIST_URL, data={"created_by_id": [str(first.user_id), str(second.user_id)]})

        items = response.json()["data"]
        assert {item["id"] for item in items} == {str(rows[first.user_id].id), str(rows[second.user_id].id)}
        assert {item["created_by_username"] for item in items} == {first.user.username, second.user.username}
        assert {item["created_by_id"] for item in items} == {str(first.user_id), str(second.user_id)}

    def test_csv_carries_the_registering_member_and_group(self, client: APIClient) -> None:
        member = GroupMemberFactory.create(role=GroupMemberRole.ADMIN)
        TransactionFactory.create(
            producer=True, buyer=member.group.account, buyer_member=member.user, created_by=member.user
        )
        client.login(member.user)

        response = client.get(path=self.CSV_URL)

        rows = list(csv.DictReader(io.StringIO(response.content.decode()), delimiter=";"))
        assert [
            (row["Created By"], row["Created By Role"], row["Buyer ID"], row["Buyer Group ID"]) for row in rows
        ] == [(member.user.username, "buyer", str(member.user_id), member.group.code)]

    @pytest.mark.parametrize(
        "url_name",
        [
            "transactions_list_csv_download",
            "transactions_list_bundle_download",
            "transactions_list_summary",
        ],
    )
    def test_list_downloads_are_for_admins(self, client: APIClient, url_name: str) -> None:
        member = GroupMemberFactory.create()
        client.login(member.user)

        response = client.get(path=reverse(url_name))

        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()["code"] == "groups.admin_required"

    def test_member_producer_shows_person_and_group(self, client: APIClient) -> None:
        member = GroupMemberFactory.create(name="Alice")
        commodity = CommodityFactory.create()
        client.login(member.user)

        response = client.post(
            path=reverse("transactions_producer_create"),
            data={"commodity_id": str(commodity.id), "volume": VOLUME, "is_buying_from_farmer": True},
            format="multipart",
        )

        assert response.status_code == HTTPStatus.OK, response.json()
        data = response.json()["data"]
        assert data["buyer"]["username"] == member.user.username
        assert data["buyer_group"] == {"code": member.group.code, "name": None}
        assert data["created_by_name"] == "Alice"
        member.refresh_from_db()
        assert member.last_synced_at is not None

    def test_deal_with_a_member_of_the_same_group_is_refused(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        other = GroupMemberFactory.create(group=member.group)
        balance = BalanceFactory.create(user=member.group.account, volume=STOCK)
        client.login(member.user)

        response = client.post(
            path=self.DOWNSTREAM_URL,
            data={
                "commodity_id": str(balance.commodity_id),
                "harvest_season_id": str(balance.harvest_season_id),
                "volume": VOLUME,
                "action": TransactionAction.SELLING,
                "recipient": json.dumps({"name": other.user.username}),
            },
            format="multipart",
        )

        assert response.status_code == HTTPStatus.CONFLICT, response.json()
        assert response.json()["code"] == "transactions.recipient_in_same_group"
        assert not Transaction.objects.exists()

    def test_former_applicant_can_get_the_transaction_accepted(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        applicant = GroupMemberFactory.create(group=member.group, status=GroupMemberStatus.DECLINED).user
        balance = BalanceFactory.create(user=applicant, volume=STOCK)
        transaction = TransactionFactory.create(
            seller=applicant,
            buyer=member.group.account,
            buyer_member=member.user,
            created_by=applicant,
            commodity=balance.commodity,
            harvest_season=balance.harvest_season,
            volume=VOLUME,
            type=TransactionType.DOWNSTREAM,
            status=TransactionStatus.PENDING,
        )
        client.login(member.user)

        response = client.patch(path=self._update_url(transaction), data={"status": TransactionStatus.ACCEPTED})

        assert response.status_code == HTTPStatus.OK, response.json()

    def test_unaddressed_request_is_signed_by_the_member_who_accepts(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        seller = UserFactory.create()
        balance = BalanceFactory.create(user=seller, volume=STOCK)
        transaction = TransactionFactory.create(
            seller=seller,
            buyer=member.group.account,
            created_by=seller,
            commodity=balance.commodity,
            harvest_season=balance.harvest_season,
            volume=VOLUME,
            type=TransactionType.DOWNSTREAM,
            status=TransactionStatus.PENDING,
        )
        client.login(member.user)

        response = client.patch(path=self._update_url(transaction), data={"status": TransactionStatus.ACCEPTED})

        assert response.status_code == HTTPStatus.OK, response.json()
        transaction.refresh_from_db()
        assert transaction.buyer_member_id == member.user_id

    def test_requests_addressed_to_a_member_who_left_wait_for_expiry(self, client: APIClient) -> None:
        admin = GroupMemberFactory.create(role=GroupMemberRole.ADMIN)
        member = GroupMemberFactory.create(group=admin.group)
        seller = UserFactory.create()
        transaction = TransactionFactory.create(
            seller=seller,
            buyer=admin.group.account,
            buyer_member=member.user,
            created_by=seller,
            type=TransactionType.DOWNSTREAM,
            status=TransactionStatus.PENDING,
        )
        client.login(member.user)

        client.post(path=reverse("groups_leave"))
        client.login(admin.user)

        response = client.patch(self._update_url(transaction), data={"status": "accepted"}, format="json")

        assert response.status_code == HTTPStatus.NOT_FOUND, response.json()
        transaction.refresh_from_db()
        assert transaction.status == TransactionStatus.PENDING
        assert not Notification.objects.filter(type=NotificationType.TRANSACTION_REJECTED).exists()

    def test_inactive_group_data_can_be_downloaded(self, client: APIClient) -> None:
        left_at = timezone.now()
        group = GroupFactory.create(frozen_at=left_at)
        member = GroupMemberFactory.create(group=group, status=GroupMemberStatus.LEFT, left_at=left_at)
        transaction = TransactionFactory.create(producer=True, buyer=group.account, created_by=member.user)
        client.login(member.user)

        response = client.get(path=reverse("groups_inactive_csv_download"))

        assert response.status_code == HTTPStatus.OK
        rows = list(csv.DictReader(io.StringIO(response.content.decode()), delimiter=";"))
        assert [row["Transaction ID"] for row in rows] == [str(transaction.id)]


class TestOfflineCutoff:
    URL = reverse("transactions_producer_create")

    def _create(self, client: APIClient, client_created_at: datetime) -> Any:
        return client.post(
            path=self.URL,
            data={
                "commodity_id": str(CommodityFactory.create().id),
                "volume": VOLUME,
                "is_buying_from_farmer": True,
                "client_created_at": client_created_at.isoformat(),
            },
            format="multipart",
        )

    def test_repeated_request_returns_the_first_transaction(self, client: APIClient) -> None:
        joined_at = timezone.now() - timedelta(days=1)
        member = GroupMemberFactory.create(joined_at=joined_at, join_seen_at=joined_at)
        client.login(member.user)
        data = {
            "commodity_id": str(CommodityFactory.create().id),
            "volume": VOLUME,
            "is_buying_from_farmer": True,
            "client_created_at": timezone.now().isoformat(),
            "client_request_id": "5b0e8d2c-1f4a-4c7e-9a3b-2d6f8e1c4a70",
        }

        first = client.post(path=self.URL, data=data, format="multipart")
        GroupMember.objects.filter(pk=member.pk).update(status=GroupMemberStatus.REMOVED, left_at=timezone.now())
        second = client.post(path=self.URL, data=data, format="multipart")

        assert first.status_code == HTTPStatus.OK, first.json()
        assert second.status_code == HTTPStatus.OK, second.json()
        assert second.json()["data"] == first.json()["data"]
        assert Transaction.objects.get().buyer_id == member.group.account_id

    def test_made_before_removal_is_booked_on_the_group(self, client: APIClient) -> None:
        removed_at = timezone.now() - timedelta(hours=1)
        member = GroupMemberFactory.create(
            status=GroupMemberStatus.REMOVED, joined_at=removed_at - timedelta(days=1), left_at=removed_at
        )
        client.login(member.user)

        response = self._create(client, removed_at - timedelta(minutes=1))

        assert response.status_code == HTTPStatus.OK, response.json()
        transaction = Transaction.objects.get()
        assert transaction.buyer_id == member.group.account_id
        assert transaction.buyer_member_id == member.user_id
        assert transaction.created_by_name == member.name
        assert transaction.client_created_at is not None

    def test_made_after_removal_is_refused(self, client: APIClient) -> None:
        removed_at = timezone.now() - timedelta(hours=1)
        member = GroupMemberFactory.create(
            status=GroupMemberStatus.REMOVED, joined_at=removed_at - timedelta(days=1), left_at=removed_at
        )
        client.login(member.user)

        response = self._create(client, removed_at + timedelta(minutes=1))

        assert response.status_code == HTTPStatus.CONFLICT, response.json()
        assert response.json()["code"] == "groups.membership_inactive"
        assert not Transaction.objects.exists()

    def test_made_after_the_removal_was_seen_is_personal(self, client: APIClient) -> None:
        removed_at = timezone.now() - timedelta(hours=1)
        member = GroupMemberFactory.create(
            status=GroupMemberStatus.REMOVED,
            joined_at=removed_at - timedelta(days=1),
            left_at=removed_at,
            removal_seen_at=removed_at,
        )
        client.login(member.user)

        response = self._create(client, removed_at + timedelta(minutes=1))

        assert response.status_code == HTTPStatus.OK, response.json()
        assert Transaction.objects.get().buyer_id == member.user_id

    def test_made_before_seeing_the_acceptance_is_personal(self, client: APIClient) -> None:
        admin = GroupMemberFactory.create(role=GroupMemberRole.ADMIN, joined_at=timezone.now())
        applicant = GroupMemberFactory.create(group=admin.group, status=GroupMemberStatus.REQUESTED)
        client.login(admin.user)
        client.patch(
            reverse("groups_request_status_update", args=(applicant.id,)), data={"status": "accepted"}, format="json"
        )
        client.login(applicant.user)

        response = self._create(client, timezone.now())

        assert response.status_code == HTTPStatus.OK, response.json()
        assert Transaction.objects.get().buyer_id == applicant.user_id

    def test_made_after_seeing_the_acceptance_is_booked_on_the_group(self, client: APIClient) -> None:
        admin = GroupMemberFactory.create(role=GroupMemberRole.ADMIN, joined_at=timezone.now())
        applicant = GroupMemberFactory.create(group=admin.group, status=GroupMemberStatus.REQUESTED)
        client.login(admin.user)
        client.patch(
            reverse("groups_request_status_update", args=(applicant.id,)), data={"status": "accepted"}, format="json"
        )
        client.login(applicant.user)
        client.get(reverse("groups_status"))

        response = self._create(client, timezone.now())

        assert response.status_code == HTTPStatus.OK, response.json()
        assert Transaction.objects.get().buyer_id == admin.group.account_id

    def test_future_time_is_refused(self, client: APIClient) -> None:
        client.login(UserFactory.create())

        response = self._create(client, timezone.now() + timedelta(hours=1))

        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert response.json()["code"] == "transactions.client_created_at_in_future"


class TestGroupConversions:
    def test_member_reads_conversion_of_another_member(self, client: APIClient) -> None:
        author = GroupMemberFactory.create(name="Alice", joined_at=timezone.now())
        reader = GroupMemberFactory.create(group=author.group, joined_at=timezone.now())
        season = HarvestSeasonFactory.create()
        input_commodity, output_commodity = CommodityFactory.create_batch(2, with_harvest_season=season)
        recipe = ConversionRecipeFactory.create()
        ConversionInputFactory.create(recipe=recipe, commodity=input_commodity, quantity=Decimal(10))
        ConversionOutputFactory.create(recipe=recipe, commodity=output_commodity, quantity=Decimal(5))
        BalanceFactory.create(user=author.group.account, commodity=input_commodity, volume=Decimal(20))
        client.login(author.user)
        created = client.post(
            reverse("transactions_conversion"),
            data={"recipe_id": str(recipe.id), "harvest_season_id": str(season.id)},
            format="json",
        )
        assert created.status_code == HTTPStatus.OK, created.json()

        client.login(reader.user)
        response = client.get(reverse("transactions_conversion_detail", args=(created.json()["data"]["group_id"],)))

        assert response.status_code == HTTPStatus.OK, response.json()
        data = response.json()["data"]
        assert (data["created_by_id"], data["created_by_username"], data["created_by_name"]) == (
            str(author.user_id),
            author.user.username,
            "Alice",
        )
        assert (len(data["inputs"]), len(data["outputs"])) == (1, 1)

    def test_repeated_conversion_request_returns_the_first_conversion(self, client: APIClient) -> None:
        user = UserFactory.create()
        season = HarvestSeasonFactory.create()
        input_commodity, output_commodity = CommodityFactory.create_batch(2, with_harvest_season=season)
        recipe = ConversionRecipeFactory.create()
        ConversionInputFactory.create(recipe=recipe, commodity=input_commodity, quantity=Decimal(10))
        ConversionOutputFactory.create(recipe=recipe, commodity=output_commodity, quantity=Decimal(5))
        BalanceFactory.create(user=user, commodity=input_commodity, volume=Decimal(20))
        client.login(user)
        data = {
            "recipe_id": str(recipe.id),
            "harvest_season_id": str(season.id),
            "client_request_id": "5b0e8d2c-1f4a-4c7e-9a3b-2d6f8e1c4a70",
        }

        first = client.post(reverse("transactions_conversion"), data=data, format="json")
        second = client.post(reverse("transactions_conversion"), data=data, format="json")

        assert first.status_code == HTTPStatus.OK, first.json()
        assert second.json()["data"] == first.json()["data"]
        assert len(first.json()["data"]["inputs"]) + len(first.json()["data"]["outputs"]) == Transaction.objects.count()
        assert Balance.objects.get(user=user, commodity=input_commodity).volume == Decimal(10)


class TestPersonalTransactionsInGroup:
    def test_member_opens_own_personal_transaction(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        transaction = TransactionFactory.create(buyer=member.user)
        client.login(member.user)

        response = client.get(reverse("transactions_detail", args=(transaction.id,)))

        assert response.status_code == HTTPStatus.OK, response.json()
        assert response.json()["data"]["id"] == str(transaction.id)

    def test_member_updates_geodata_of_own_personal_transaction(
        self, client: APIClient, geo_json_file: BufferedReader, mock_default_storage: MagicMock
    ) -> None:
        member = GroupMemberFactory.create()
        transaction = TransactionFactory.create(buyer=member.user)
        client.login(member.user)

        response = client.patch(
            reverse("transactions_geodata_update", args=(transaction.id,)),
            data={"location": TransactionLocation.FILE, "location_file": geo_json_file},
            format="multipart",
        )

        assert response.status_code == HTTPStatus.OK, response.json()
        transaction.refresh_from_db()
        assert transaction.location == TransactionLocation.FILE
        mock_default_storage.save.assert_called_once()

    def test_member_cannot_open_other_personal_transaction(self, client: APIClient) -> None:
        member = GroupMemberFactory.create()
        transaction = TransactionFactory.create()
        client.login(member.user)

        response = client.get(reverse("transactions_detail", args=(transaction.id,)))

        assert response.status_code == HTTPStatus.NOT_FOUND
