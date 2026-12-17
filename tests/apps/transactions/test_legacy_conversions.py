import importlib
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from django.apps import apps
from freezegun.api import FrozenDateTimeFactory

from tests.factories.balances import BalanceFactory
from tests.factories.commodities import CommodityFactory, CommodityGroupFactory
from tests.factories.harvest_seasons import HarvestSeasonCommodityFactory, HarvestSeasonFactory
from tests.factories.transactions import TransactionFactory, create_conversion
from tests.factories.users import UserFactory
from tests.helpers.constants import DEFAULT_DATETIME
from whimo.db.enums import HarvestSeasonStatus, TransactionStatus, TransactionType
from whimo.db.models import Balance, HarvestSeason, Transaction, User
from whimo.db.storages.transactions import TransactionsStorage

migration = importlib.import_module("whimo.db.migrations.0021_group_legacy_conversions")
restamp_migration = importlib.import_module("whimo.db.migrations.0022_restamp_legacy_conversion_seasons")

pytestmark = [pytest.mark.django_db]


class TestGroupLegacyConversionsMigration:
    def test_a_single_season_cluster_becomes_one_conversion(self, freezer: FrozenDateTimeFactory) -> None:
        # Arrange
        freezer.move_to(DEFAULT_DATETIME)

        user = UserFactory.create()
        conversion = create_conversion(user, None, inputs=[Decimal(10)], outputs=[Decimal(5), Decimal(3)])

        # Act
        migration.group_legacy_conversions(apps, None)

        # Assert
        group_ids = {
            transaction.group_id for transaction in Transaction.objects.filter(pk__in=[row.pk for row in conversion])
        }
        assert len(group_ids) == 1
        assert None not in group_ids

    def test_a_cluster_across_two_seasons_stays_ungrouped(self, freezer: FrozenDateTimeFactory) -> None:
        # Arrange
        freezer.move_to(DEFAULT_DATETIME)

        user = UserFactory.create()
        conversion = create_conversion(user, None, inputs=[Decimal(10)], outputs=[Decimal(5)])

        other_season = HarvestSeasonFactory.create()
        output = conversion[1]
        output.harvest_season = other_season
        output.commodity = CommodityFactory.create(with_harvest_season=other_season)
        output.save(update_fields=["harvest_season", "commodity"])

        # Act
        migration.group_legacy_conversions(apps, None)

        # Assert
        assert not Transaction.objects.filter(group_id__isnull=False).exists()

    def test_clusters_of_two_users_stay_apart(self, freezer: FrozenDateTimeFactory) -> None:
        # Arrange
        freezer.move_to(DEFAULT_DATETIME)

        first = create_conversion(UserFactory.create(), None, inputs=[Decimal(10)], outputs=[Decimal(5)])
        second = create_conversion(UserFactory.create(), None, inputs=[Decimal(10)], outputs=[Decimal(5)])

        # Act
        migration.group_legacy_conversions(apps, None)

        # Assert
        groups = {
            transaction.pk: transaction.group_id
            for transaction in Transaction.objects.filter(pk__in=[row.pk for row in first + second])
        }
        assert groups[first[0].pk] == groups[first[1].pk]
        assert groups[second[0].pk] == groups[second[1].pk]
        assert groups[first[0].pk] != groups[second[0].pk]

    def test_a_second_run_changes_nothing(self, freezer: FrozenDateTimeFactory) -> None:
        # Arrange
        freezer.move_to(DEFAULT_DATETIME)

        create_conversion(UserFactory.create(), None, inputs=[Decimal(10)], outputs=[Decimal(5)])
        migration.group_legacy_conversions(apps, None)
        groups = dict(Transaction.objects.values_list("pk", "group_id"))

        # Act
        migration.group_legacy_conversions(apps, None)

        # Assert
        assert dict(Transaction.objects.values_list("pk", "group_id")) == groups


class TestLegacyConversionChain:
    def test_an_output_without_group_id_pulls_no_inputs(self, freezer: FrozenDateTimeFactory) -> None:
        # Arrange
        freezer.move_to(DEFAULT_DATETIME)

        owner, stranger = UserFactory.create(), UserFactory.create()
        harvest_season = HarvestSeasonFactory.create()
        commodity = CommodityFactory.create(with_harvest_season=harvest_season)

        stranger_input = TransactionFactory.create(
            type=TransactionType.CONVERSION,
            status=TransactionStatus.ACCEPTED,
            group_id=None,
            commodity=commodity,
            harvest_season=harvest_season,
            volume=Decimal(-10),
            seller=stranger,
            buyer=None,
            created_by=stranger,
        )

        freezer.move_to(DEFAULT_DATETIME + timedelta(hours=1))
        output = TransactionFactory.create(
            type=TransactionType.CONVERSION,
            status=TransactionStatus.ACCEPTED,
            group_id=None,
            commodity=commodity,
            harvest_season=harvest_season,
            volume=Decimal(5),
            seller=None,
            buyer=owner,
            created_by=owner,
        )

        # Act
        chain = TransactionsStorage.get_chain_transactions(output.id)

        # Assert
        assert {transaction.pk for transaction in chain} == {output.pk}
        assert stranger_input.pk not in {transaction.pk for transaction in chain}

    def test_a_grouped_output_still_pulls_its_own_inputs(self, freezer: FrozenDateTimeFactory) -> None:
        # Arrange
        freezer.move_to(DEFAULT_DATETIME)

        owner = UserFactory.create()
        conversion_input, output = create_conversion(owner, UUID(int=1), inputs=[Decimal(10)], outputs=[Decimal(5)])

        # Act
        chain = TransactionsStorage.get_chain_transactions(output.id)

        # Assert
        assert {transaction.pk for transaction in chain} == {output.pk, conversion_input.pk}


class TestRestampLegacyConversionSeasonsMigration:
    @staticmethod
    def _cross_season_conversion(user: User) -> tuple[HarvestSeason, Transaction, Transaction]:
        group = CommodityGroupFactory.create()
        past = HarvestSeasonFactory.create(
            commodity_group=group,
            status=HarvestSeasonStatus.PAST,
            start_date=date(2024, 9, 1),
            end_date=date(2025, 9, 1),
        )
        active = HarvestSeasonFactory.create(
            commodity_group=group,
            status=HarvestSeasonStatus.ACTIVE,
            start_date=date(2025, 9, 1),
            end_date=date(2026, 9, 1),
        )

        consumed = CommodityFactory.create(group=group, with_harvest_season=past)
        produced = CommodityFactory.create(group=group, with_harvest_season=past)
        HarvestSeasonCommodityFactory.create(harvest_season=active, commodity=produced)

        conversion_input = TransactionFactory.create(
            type=TransactionType.CONVERSION,
            status=TransactionStatus.ACCEPTED,
            group_id=None,
            commodity=consumed,
            harvest_season=past,
            volume=Decimal(-10),
            seller=user,
            buyer=None,
            created_by=user,
        )
        output = TransactionFactory.create(
            type=TransactionType.CONVERSION,
            status=TransactionStatus.ACCEPTED,
            group_id=None,
            commodity=produced,
            harvest_season=active,
            volume=Decimal(5),
            seller=None,
            buyer=user,
            created_by=user,
        )
        BalanceFactory.create(user=user, commodity=produced, harvest_season=active, volume=Decimal(5))

        return past, conversion_input, output

    def test_a_cross_season_cluster_moves_to_the_input_season(self, freezer: FrozenDateTimeFactory) -> None:
        # Arrange
        freezer.move_to(DEFAULT_DATETIME)

        user = UserFactory.create()
        past, conversion_input, output = self._cross_season_conversion(user)

        # Act
        restamp_migration.restamp_legacy_conversion_seasons(apps, None)

        # Assert
        conversion_input.refresh_from_db()
        output.refresh_from_db()

        assert output.harvest_season_id == past.pk
        assert conversion_input.group_id == output.group_id
        assert output.group_id is not None

    def test_a_moved_output_carries_its_balance_along(self, freezer: FrozenDateTimeFactory) -> None:
        # Arrange
        freezer.move_to(DEFAULT_DATETIME)

        user = UserFactory.create()
        past, _, output = self._cross_season_conversion(user)
        active_id = output.harvest_season_id

        # Act
        restamp_migration.restamp_legacy_conversion_seasons(apps, None)

        # Assert
        volumes = {
            balance.harvest_season_id: balance.volume
            for balance in Balance.objects.filter(user=user, commodity=output.commodity)
        }
        assert volumes[past.pk] == Decimal(5)
        assert volumes[active_id] == Decimal(0)

    def test_an_output_sold_on_stays_ungrouped(self, freezer: FrozenDateTimeFactory) -> None:
        # Arrange
        freezer.move_to(DEFAULT_DATETIME)

        user = UserFactory.create()
        _, _, output = self._cross_season_conversion(user)

        freezer.move_to(DEFAULT_DATETIME + timedelta(hours=1))
        TransactionFactory.create(
            status=TransactionStatus.ACCEPTED,
            commodity=output.commodity,
            harvest_season=output.harvest_season,
            volume=Decimal(5),
            seller=user,
            created_by=user,
        )

        # Act
        restamp_migration.restamp_legacy_conversion_seasons(apps, None)

        # Assert
        assert not Transaction.objects.filter(type=TransactionType.CONVERSION, group_id__isnull=False).exists()

    def test_a_second_run_changes_nothing(self, freezer: FrozenDateTimeFactory) -> None:
        # Arrange
        freezer.move_to(DEFAULT_DATETIME)

        user = UserFactory.create()
        self._cross_season_conversion(user)
        restamp_migration.restamp_legacy_conversion_seasons(apps, None)

        seasons = dict(Transaction.objects.values_list("pk", "harvest_season_id"))
        groups = dict(Transaction.objects.values_list("pk", "group_id"))
        volumes = dict(Balance.objects.values_list("pk", "volume"))

        # Act
        restamp_migration.restamp_legacy_conversion_seasons(apps, None)

        # Assert
        assert dict(Transaction.objects.values_list("pk", "harvest_season_id")) == seasons
        assert dict(Transaction.objects.values_list("pk", "group_id")) == groups
        assert dict(Balance.objects.values_list("pk", "volume")) == volumes
