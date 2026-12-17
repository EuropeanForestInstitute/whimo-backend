from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import cast
from uuid import UUID

from django.conf import settings
from django.utils import timezone

from whimo.commodities.mappers.commodities import CommoditiesMapper
from whimo.common.utils import localized_name
from whimo.db.enums import TransactionAction, TransactionLocation, TransactionStatus, TransactionType
from whimo.db.enums.transactions import TransactionTraceability
from whimo.db.models import ConversionRecipe, Transaction, User
from whimo.groups.schemas.dto import GroupRefDTO
from whimo.harvest_seasons.mappers import HarvestSeasonsMapper
from whimo.transactions.schemas.dto import (
    ConversionDTO,
    ConversionItemDTO,
    ConversionRecipeDTO,
    ConversionTransactionDTO,
    TransactionDTO,
)
from whimo.transactions.schemas.requests import TransactionDownstreamCreateRequest, TransactionProducerCreateRequest
from whimo.users.mappers.users import UsersMapper
from whimo.users.schemas.dto import UserDTO


@dataclass(slots=True)
class TransactionsMapper:
    @staticmethod
    def to_dto(
        entity: Transaction,
        user_id: UUID,
        with_gadgets: bool = True,
        with_parties: bool = True,
    ) -> TransactionDTO:
        if entity.buyer_id == user_id:
            action = TransactionAction.BUYING
        elif entity.seller_id == user_id:
            action = TransactionAction.SELLING
        else:
            action = None

        commodity = CommoditiesMapper.to_dto_with_group(entity.commodity)
        seller = TransactionsMapper._to_party_dto(entity.seller, entity.seller_member, with_gadgets, with_parties)
        buyer = TransactionsMapper._to_party_dto(entity.buyer, entity.buyer_member, with_gadgets, with_parties)

        return TransactionDTO(
            id=entity.id,
            created_at=entity.created_at,
            # ---
            type=TransactionType(entity.type),
            group_id=entity.group_id,
            status=TransactionStatus(entity.status),
            action=action,
            traceability=TransactionTraceability(entity.traceability) if entity.traceability else None,
            # ---
            location=TransactionLocation(entity.location) if entity.location else None,
            # ---
            transaction_latitude=entity.transaction_latitude,
            transaction_longitude=entity.transaction_longitude,
            # ---
            farm_latitude=entity.farm_latitude,
            farm_longitude=entity.farm_longitude,
            # ---
            commodity=commodity,
            harvest_season=HarvestSeasonsMapper.to_dto(entity.harvest_season),
            volume=entity.volume,
            signed_volume=-abs(entity.volume) if action == TransactionAction.SELLING else abs(entity.volume),
            # ---
            is_buying_from_farmer=entity.is_buying_from_farmer,
            is_automatic=entity.is_automatic,
            expires_at=entity.expires_at,
            updated_at=entity.updated_at,
            # ---
            seller=seller,
            seller_group=TransactionsMapper._to_group_ref_dto(entity.seller) if with_parties else None,
            buyer=buyer,
            buyer_group=TransactionsMapper._to_group_ref_dto(entity.buyer) if with_parties else None,
            created_by_id=entity.created_by_id if with_parties else None,
            created_by_username=entity.created_by.username if with_parties else None,
            created_by_name=entity.created_by_name if with_parties else None,
        )

    @staticmethod
    def _to_party_dto(
        account: User | None, member: User | None, with_gadgets: bool, with_parties: bool
    ) -> UserDTO | None:
        person = member if account and account.is_group else account
        return UsersMapper.to_dto(person, with_gadgets) if person and with_parties else None

    @staticmethod
    def _to_group_ref_dto(account: User | None) -> GroupRefDTO | None:
        return GroupRefDTO(code=account.group.code, name=account.group.name) if account and account.is_group else None

    @staticmethod
    def to_dto_list(
        entities: list[Transaction | list[Transaction]],
        user_id: UUID,
        with_parties: bool = True,
    ) -> list[TransactionDTO | ConversionTransactionDTO]:
        return [
            TransactionsMapper.to_conversion_dto(entity)
            if isinstance(entity, list)
            else TransactionsMapper.to_dto(
                entity,
                user_id,
                with_parties=with_parties or user_id in (entity.buyer_id, entity.seller_id),
            )
            for entity in entities
        ]

    @staticmethod
    def to_conversion_dto(entities: list[Transaction]) -> ConversionTransactionDTO:
        entities = sorted(entities, key=lambda entity: -abs(entity.volume))
        head = entities[0]

        return ConversionTransactionDTO(
            group_id=cast(UUID, head.group_id),
            created_at=head.created_at,
            # ---
            type=TransactionType(head.type),
            status=TransactionStatus(head.status),
            traceability=TransactionTraceability(head.traceability) if head.traceability else None,
            # ---
            harvest_season=HarvestSeasonsMapper.to_dto(head.harvest_season),
            inputs=[TransactionsMapper.to_conversion_item_dto(entity) for entity in entities if entity.seller_id],
            outputs=[TransactionsMapper.to_conversion_item_dto(entity) for entity in entities if entity.buyer_id],
            # ---
            created_by_id=head.created_by_id,
            created_by_username=head.created_by.username if head.created_by else None,
            created_by_name=head.created_by_name,
        )

    @staticmethod
    def to_conversion_item_dto(entity: Transaction) -> ConversionItemDTO:
        return ConversionItemDTO(
            id=entity.id,
            commodity=CommoditiesMapper.to_dto_with_group(entity.commodity),
            volume=entity.volume,
        )

    @staticmethod
    def from_producer_request(
        user_id: UUID,
        created_by_id: UUID,
        traceability: TransactionTraceability,
        harvest_season_id: UUID,
        request: TransactionProducerCreateRequest,
    ) -> Transaction:
        return Transaction(
            type=TransactionType.PRODUCER,
            status=TransactionStatus.ACCEPTED,
            traceability=traceability,
            # ---
            location=request.location,
            # ---
            transaction_latitude=request.transaction_latitude,
            transaction_longitude=request.transaction_longitude,
            # ---
            farm_latitude=request.farm_latitude,
            farm_longitude=request.farm_longitude,
            # ---
            commodity_id=request.commodity_id,
            harvest_season_id=harvest_season_id,
            volume=request.volume,
            # ---
            is_buying_from_farmer=request.is_buying_from_farmer,
            is_automatic=False,
            expires_at=None,
            # ---
            seller_id=None,
            buyer_id=user_id,
            created_by_id=created_by_id,
            client_created_at=request.client_created_at,
            client_request_id=request.client_request_id,
        )

    @staticmethod
    def from_downstream_request(
        created_by_id: UUID,
        seller_id: UUID | None,
        buyer_id: UUID | None,
        harvest_season_id: UUID,
        request: TransactionDownstreamCreateRequest,
    ) -> Transaction:
        return Transaction(
            type=TransactionType.DOWNSTREAM,
            status=TransactionStatus.PENDING,
            traceability=None,
            # ---
            location=None,
            # ---
            transaction_latitude=request.transaction_latitude,
            transaction_longitude=request.transaction_longitude,
            # ---
            farm_latitude=None,
            farm_longitude=None,
            # ---
            commodity_id=request.commodity_id,
            harvest_season_id=harvest_season_id,
            volume=request.volume,
            # ---
            is_buying_from_farmer=False,
            is_automatic=False,
            expires_at=timezone.now() + timedelta(days=settings.WHIMO_TRANSACTION_EXPIRATION_DAYS),
            # ---
            seller_id=seller_id,
            buyer_id=buyer_id,
            created_by_id=created_by_id,
            client_created_at=request.client_created_at,
            client_request_id=request.client_request_id,
        )

    @staticmethod
    def to_automatic_transaction(
        user_id: UUID,
        created_by_id: UUID,
        commodity_id: UUID,
        harvest_season_id: UUID,
        negative_volume: Decimal,
    ) -> Transaction:
        return Transaction(
            type=TransactionType.PRODUCER,
            status=TransactionStatus.ACCEPTED,
            traceability=TransactionTraceability.INCOMPLETE,
            # ---
            location=None,
            # ---
            transaction_longitude=None,
            transaction_latitude=None,
            # ---
            farm_longitude=None,
            farm_latitude=None,
            # ---
            commodity_id=commodity_id,
            harvest_season_id=harvest_season_id,
            volume=-negative_volume,
            # ---
            is_buying_from_farmer=False,
            is_automatic=True,
            expires_at=None,
            # ---
            seller_id=None,
            buyer_id=user_id,
            created_by_id=created_by_id,
        )

    @staticmethod
    def to_conversion_transaction(  # noqa: PLR0913 Too many arguments in function definition
        user_id: UUID,
        created_by_id: UUID,
        commodity_id: UUID,
        harvest_season_id: UUID,
        volume: Decimal,
        traceability: TransactionTraceability,
        is_input: bool,
        group_id: UUID,
    ) -> Transaction:
        return Transaction(
            type=TransactionType.CONVERSION,
            status=TransactionStatus.ACCEPTED,
            traceability=traceability,
            group_id=group_id,
            # ---
            location=None,
            # ---
            transaction_longitude=None,
            transaction_latitude=None,
            # ---
            farm_longitude=None,
            farm_latitude=None,
            # ---
            commodity_id=commodity_id,
            harvest_season_id=harvest_season_id,
            volume=-volume if is_input else volume,
            # ---
            is_buying_from_farmer=False,
            is_automatic=False,
            expires_at=None,
            # ---
            seller_id=user_id if is_input else None,
            buyer_id=None if is_input else user_id,
            created_by_id=created_by_id,
        )

    @staticmethod
    def to_conversion_recipe_dto(recipe: ConversionRecipe) -> ConversionRecipeDTO:
        inputs = [
            ConversionDTO(
                id=input_item.id,
                commodity=CommoditiesMapper.to_dto_with_group(input_item.commodity),
                quantity=input_item.quantity,
            )
            for input_item in recipe.inputs_list
        ]

        outputs = [
            ConversionDTO(
                id=output_item.id,
                commodity=CommoditiesMapper.to_dto_with_group(output_item.commodity),
                quantity=output_item.quantity,
            )
            for output_item in recipe.outputs_list
        ]

        return ConversionRecipeDTO(
            id=recipe.id,
            name=localized_name(recipe.name, recipe.name_variants),
            inputs=inputs,
            outputs=outputs,
        )

    @staticmethod
    def to_conversion_recipe_dto_list(recipes: list[ConversionRecipe]) -> list[ConversionRecipeDTO]:
        return [TransactionsMapper.to_conversion_recipe_dto(recipe) for recipe in recipes]
