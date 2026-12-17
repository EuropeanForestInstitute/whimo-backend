from typing import Any, cast
from uuid import UUID

from django.http import HttpResponse
from rest_framework import views
from rest_framework.request import Request
from rest_framework.response import Response

from whimo.common.schemas.base import DataResponse, PaginatedDataResponse
from whimo.common.throttling import DownloadThrottle
from whimo.common.utils import get_acting_user_id
from whimo.db.models import User
from whimo.groups.services import GroupsService
from whimo.transactions.export.resources import TransactionChainUserResource, TransactionUserResource
from whimo.transactions.mappers import TransactionsMapper
from whimo.transactions.schemas.dto import ChainFeatureCollectionDTO, TransactionStatusUpdateDTO
from whimo.transactions.schemas.requests import (
    ConversionCreateRequest,
    ConversionRecipeListRequest,
    TransactionDownstreamCreateRequest,
    TransactionGeodataUpdateRequest,
    TransactionListRequest,
    TransactionProducerCreateRequest,
    TransactionStatusUpdateRequest,
)
from whimo.transactions.schemas.responses import (
    ConversionCompletedResponse,
    TransactionGeodataRequestedResponse,
    TransactionGeodataUpdatedResponse,
    TransactionNotificationResentResponse,
    TransactionStatusUpdatedResponse,
)
from whimo.transactions.services import TransactionsService


class TransactionListView(views.APIView):
    def get(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = TransactionListRequest.parse(request, from_query_params=True)
        GroupsService.mark_synced(user=cast(User, request.user))
        items, pagination = TransactionsService.list_transactions(user_id=get_acting_user_id(request), request=payload)

        response = TransactionsMapper.to_dto_list(
            entities=items,
            user_id=get_acting_user_id(request),
            with_parties=not payload.buyer_id,
        )
        return PaginatedDataResponse(data=response, pagination=pagination).as_response()


class TransactionListCsvDownloadView(views.APIView):
    throttle_classes = [DownloadThrottle]

    def get(self, request: Request, *_: Any, **__: Any) -> HttpResponse:
        payload = TransactionListRequest.parse(request, from_query_params=True)
        GroupsService.ensure_can_download(user_id=request.user.id)
        transactions = TransactionsService.get_list_csv_export(user_id=get_acting_user_id(request), request=payload)

        resource_class = TransactionChainUserResource if payload.include_chain else TransactionUserResource
        resource = resource_class(user_id=get_acting_user_id(request))
        dataset = resource.export(transactions)
        csv_data = dataset.export("csv", delimiter=";")

        response = HttpResponse(csv_data, content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="transactions.csv"'
        response["X-Total-Transactions"] = str(len(transactions))
        return response


class TransactionDetailView(views.APIView):
    def get(self, request: Request, transaction_id: UUID, *_: Any, **__: Any) -> Response:
        account_id = TransactionsService.get_account_id(request.user.id, get_acting_user_id(request), transaction_id)
        transaction = TransactionsService.get(user_id=account_id, transaction_id=transaction_id)

        response = TransactionsMapper.to_dto(entity=transaction, user_id=account_id)
        return DataResponse(data=response).as_response()


class TransactionTraceabilityCountsView(views.APIView):
    def get(self, request: Request, transaction_id: UUID, *_: Any, **__: Any) -> Response:
        counts = TransactionsService.get_seller_traceability_counts(
            user_id=get_acting_user_id(request),
            transaction_id=transaction_id,
        )
        return DataResponse(data=counts).as_response()


class TransactionListLocationBundleDownloadView(views.APIView):
    throttle_classes = [DownloadThrottle]

    def get(self, request: Request, *_: Any, **__: Any) -> HttpResponse:
        payload = TransactionListRequest.parse(request, from_query_params=True)
        GroupsService.ensure_can_download(user_id=request.user.id)
        zip_data, bundle_dto = TransactionsService.get_list_location_bundle(
            user_id=get_acting_user_id(request), request=payload
        )

        response = HttpResponse(zip_data, content_type="application/zip")
        response["Content-Disposition"] = 'attachment; filename="transactions_location_bundle.zip"'
        response["X-Geojson-Merged-Transactions"] = str(len(bundle_dto.geojson_merged_transactions))
        response["X-Custom-Location-File-Transactions"] = str(len(bundle_dto.custom_location_file_transactions))
        response["X-No-Location-File-Transactions"] = str(len(bundle_dto.no_location_file_transactions))
        return response


class TransactionListLocationSummaryView(views.APIView):
    throttle_classes = [DownloadThrottle]

    def get(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = TransactionListRequest.parse(request, from_query_params=True)
        GroupsService.ensure_can_download(user_id=request.user.id)
        summary = TransactionsService.get_list_location_summary(user_id=get_acting_user_id(request), request=payload)

        return DataResponse(data=summary).as_response()


class TransactionProducerCreateView(views.APIView):
    def post(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = TransactionProducerCreateRequest.parse(request)
        if requested := TransactionsService.get_requested(request.user.id, payload.client_request_id):
            account_id, transaction = requested
        else:
            GroupsService.mark_synced(user=cast(User, request.user))
            account_id = GroupsService.resolve_account_id(cast(User, request.user), payload.client_created_at)
            transaction = TransactionsService.create_producer(
                user_id=account_id,
                created_by_id=request.user.id,
                request=payload,
            )

        response = TransactionsMapper.to_dto(entity=transaction, user_id=account_id)
        return DataResponse(data=response).as_response()


class TransactionDownstreamCreateView(views.APIView):
    def post(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = TransactionDownstreamCreateRequest.parse(request)
        if requested := TransactionsService.get_requested(request.user.id, payload.client_request_id):
            account_id, transaction = requested
        else:
            GroupsService.mark_synced(user=cast(User, request.user))
            account_id = GroupsService.resolve_account_id(cast(User, request.user), payload.client_created_at)
            transaction = TransactionsService.create_downstream(
                user_id=account_id,
                created_by_id=request.user.id,
                request=payload,
            )

        response = TransactionsMapper.to_dto(entity=transaction, user_id=account_id)
        return DataResponse(data=response).as_response()


class ConversionView(views.APIView):
    def get(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = ConversionRecipeListRequest.parse(request, from_query_params=True)
        items, pagination = TransactionsService.list_conversion_recipes(request=payload)

        response = TransactionsMapper.to_conversion_recipe_dto_list(items)
        return PaginatedDataResponse(data=response, pagination=pagination).as_response()

    def post(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = ConversionCreateRequest.parse(request)
        conversion = TransactionsService.get_requested_conversion(request.user.id, payload.client_request_id)
        if not conversion:
            GroupsService.mark_synced(user=cast(User, request.user))
            account_id = GroupsService.resolve_account_id(cast(User, request.user), payload.client_created_at)
            conversion = TransactionsService.create_conversion(
                user_id=account_id,
                created_by_id=request.user.id,
                request=payload,
            )

        response = TransactionsMapper.to_conversion_dto(conversion)
        return ConversionCompletedResponse(data=response).as_response()


class ConversionDetailView(views.APIView):
    def get(self, request: Request, group_id: UUID, *_: Any, **__: Any) -> Response:
        conversion = TransactionsService.get_conversion(user_id=get_acting_user_id(request), group_id=group_id)

        response = TransactionsMapper.to_conversion_dto(conversion)
        return DataResponse(data=response).as_response()


class TransactionStatusUpdateView(views.APIView):
    def patch(self, request: Request, transaction_id: UUID, *_: Any, **__: Any) -> Response:
        payload = TransactionStatusUpdateRequest.parse(request)
        transaction, automatic_transaction = TransactionsService.update_status(
            user_id=get_acting_user_id(request),
            created_by_id=request.user.id,
            transaction_id=transaction_id,
            request=payload,
        )

        response = TransactionStatusUpdateDTO(
            transaction=TransactionsMapper.to_dto(transaction, get_acting_user_id(request)),
            automatic_transaction=(
                TransactionsMapper.to_dto(automatic_transaction, get_acting_user_id(request))
                if automatic_transaction
                else None
            ),
        )
        return TransactionStatusUpdatedResponse(data=response).as_response()


class TransactionGeodataUpdateView(views.APIView):
    def patch(self, request: Request, transaction_id: UUID, *_: Any, **__: Any) -> Response:
        payload = TransactionGeodataUpdateRequest.parse(request)
        TransactionsService.update_geodata(
            user_id=TransactionsService.get_account_id(request.user.id, get_acting_user_id(request), transaction_id),
            transaction_id=transaction_id,
            request=payload,
        )

        return TransactionGeodataUpdatedResponse().as_response()


class TransactionGeodataRequestView(views.APIView):
    def post(self, request: Request, transaction_id: UUID, *_: Any, **__: Any) -> Response:
        TransactionsService.request_missing_geodata(user_id=get_acting_user_id(request), transaction_id=transaction_id)
        return TransactionGeodataRequestedResponse().as_response()


class TransactionNotificationResendView(views.APIView):
    def post(self, request: Request, transaction_id: UUID, *_: Any, **__: Any) -> Response:
        TransactionsService.resend_notification(user_id=get_acting_user_id(request), transaction_id=transaction_id)
        return TransactionNotificationResentResponse().as_response()


class ChainFeatureCollectionDownloadView(views.APIView):
    throttle_classes = [DownloadThrottle]

    def get(self, request: Request, transaction_id: UUID, *_: Any, **__: Any) -> Response:
        TransactionsService.check_chain_access(user_id=get_acting_user_id(request), transaction_id=transaction_id)
        data = TransactionsService.get_chain_feature_collection(transaction_id=transaction_id)
        feature_collection, succeed_transactions, failed_transactions = data

        response = ChainFeatureCollectionDTO(
            feature_collection=feature_collection,
            succeed_transactions=succeed_transactions,
            failed_transactions=failed_transactions,
        )
        return DataResponse(data=response).as_response(by_alias=True)


class ChainCsvDownloadView(views.APIView):
    throttle_classes = [DownloadThrottle]

    def get(self, request: Request, transaction_id: UUID, *_: Any, **__: Any) -> HttpResponse:
        TransactionsService.check_chain_access(user_id=get_acting_user_id(request), transaction_id=transaction_id)
        chain_transactions = TransactionsService.get_chain_csv_export(transaction_id)

        resource = TransactionUserResource(user_id=get_acting_user_id(request))
        dataset = resource.export(chain_transactions)
        csv_data = dataset.export("csv", delimiter=";")

        response = HttpResponse(csv_data, content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="transaction_{transaction_id}_chain.csv"'
        response["X-Total-Transactions"] = str(len(chain_transactions))
        return response


class ChainLocationBundleDownloadView(views.APIView):
    throttle_classes = [DownloadThrottle]

    def get(self, request: Request, transaction_id: UUID, *_: Any, **__: Any) -> HttpResponse:
        TransactionsService.check_chain_access(user_id=get_acting_user_id(request), transaction_id=transaction_id)
        zip_data, bundle_dto = TransactionsService.get_chain_location_bundle(transaction_id=transaction_id)

        response = HttpResponse(zip_data, content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="transaction_{transaction_id}_location_bundle.zip"'
        response["X-Geojson-Merged-Transactions"] = str(len(bundle_dto.geojson_merged_transactions))
        response["X-Custom-Location-File-Transactions"] = str(len(bundle_dto.custom_location_file_transactions))
        response["X-No-Location-File-Transactions"] = str(len(bundle_dto.no_location_file_transactions))
        return response
