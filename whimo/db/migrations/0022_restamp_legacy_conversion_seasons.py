import logging
from collections import defaultdict
from uuid import UUID, uuid4

from django.db import migrations

logger = logging.getLogger(__name__)


def cluster_legacy_conversions(transactions: list[dict]) -> dict[tuple, list[dict]]:
    clusters = defaultdict(list)
    for transaction in transactions:
        clusters[(transaction["created_by_id"], transaction["created_at"].replace(microsecond=0))].append(transaction)

    return clusters


def find_input_season(cluster: list[dict]) -> UUID | None:
    inputs = [transaction for transaction in cluster if transaction["seller_id"]]
    outputs = [transaction for transaction in cluster if transaction["buyer_id"]]
    seasons = {transaction["harvest_season_id"] for transaction in inputs}

    if not inputs or not outputs or len(seasons) != 1:
        return None

    return seasons.pop()


def is_movable(apps, transaction: dict, harvest_season_id: UUID) -> bool:
    Transaction = apps.get_model("db", "Transaction")
    HarvestSeasonCommodity = apps.get_model("db", "HarvestSeasonCommodity")

    covered = HarvestSeasonCommodity.objects.filter(
        harvest_season_id=harvest_season_id,
        commodity_id=transaction["commodity_id"],
    ).exists()
    if not covered:
        return False

    # Volume already sold on after the conversion sits in chains of its own season:
    # moving only this row would leave those sales without the volume they consumed.
    return not (
        Transaction.objects.filter(
            commodity_id=transaction["commodity_id"],
            seller_id=transaction["seller_id"] or transaction["buyer_id"],
            created_at__gt=transaction["created_at"],
        )
        .exclude(id=transaction["id"])
        .exists()
    )


def move_balance(apps, transaction: dict, harvest_season_id: UUID) -> None:
    Balance = apps.get_model("db", "Balance")

    owner_id = transaction["seller_id"] or transaction["buyer_id"]
    source, _ = Balance.objects.get_or_create(
        user_id=owner_id,
        commodity_id=transaction["commodity_id"],
        harvest_season_id=transaction["harvest_season_id"],
    )
    target, _ = Balance.objects.get_or_create(
        user_id=owner_id,
        commodity_id=transaction["commodity_id"],
        harvest_season_id=harvest_season_id,
    )

    source.volume -= transaction["volume"]
    target.volume += transaction["volume"]

    source.save(update_fields=["volume", "updated_at"])
    target.save(update_fields=["volume", "updated_at"])


def restamp_legacy_conversion_seasons(apps, schema_editor) -> None:
    Transaction = apps.get_model("db", "Transaction")

    transactions = list(
        Transaction.objects.filter(type="conversion", group_id__isnull=True).values(
            "id",
            "created_at",
            "created_by_id",
            "commodity_id",
            "harvest_season_id",
            "seller_id",
            "buyer_id",
            "volume",
        )
    )

    untouched: list[UUID] = []
    for cluster in cluster_legacy_conversions(transactions).values():
        harvest_season_id = find_input_season(cluster)
        strays = [transaction for transaction in cluster if transaction["harvest_season_id"] != harvest_season_id]

        if harvest_season_id is None or not all(is_movable(apps, stray, harvest_season_id) for stray in strays):
            untouched.extend(transaction["id"] for transaction in cluster)
            continue

        for stray in strays:
            move_balance(apps, stray, harvest_season_id)

        Transaction.objects.filter(id__in=[stray["id"] for stray in strays]).update(harvest_season_id=harvest_season_id)
        Transaction.objects.filter(id__in=[transaction["id"] for transaction in cluster]).update(group_id=uuid4())

    if untouched:
        logger.warning(
            "%s legacy conversion rows stay ungrouped: %s",
            len(untouched),
            ", ".join(sorted(str(transaction_id) for transaction_id in untouched)),
        )


class Migration(migrations.Migration):
    dependencies = [
        ("db", "0021_group_legacy_conversions"),
    ]

    operations = [
        migrations.RunPython(restamp_legacy_conversion_seasons, migrations.RunPython.noop),
    ]
