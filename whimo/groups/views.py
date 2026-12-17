from typing import Any
from uuid import UUID

from django.http import HttpResponse
from rest_framework import status, views
from rest_framework.request import Request
from rest_framework.response import Response

from whimo.common.schemas.base import DataResponse, PaginatedDataResponse, PaginationRequest
from whimo.common.throttling import DefaultUserThrottle, DownloadThrottle, GroupJoinThrottle
from whimo.groups.schemas.requests import (
    GroupCreateRequest,
    GroupDecisionRequest,
    GroupInvitationDecisionRequest,
    GroupInviteRequest,
    GroupJoinRequest,
    GroupMemberListRequest,
    GroupUpdateRequest,
)
from whimo.groups.schemas.responses import (
    GroupAdminOfferSentResponse,
    GroupJoinRequestCancelledResponse,
    GroupJoinRequestResentResponse,
    GroupMemberRemovedResponse,
    GroupRemovalSeenResponse,
    GroupRequestUpdatedResponse,
)
from whimo.groups.services import GroupsService
from whimo.transactions.export.resources import TransactionUserResource
from whimo.transactions.schemas.requests import TransactionListRequest
from whimo.transactions.services import TransactionsService


class GroupStatusView(views.APIView):
    def get(self, request: Request, *_: Any, **__: Any) -> Response:
        response = GroupsService.get_status(user_id=request.user.id)
        return DataResponse(data=response).as_response()


class GroupCreateView(views.APIView):
    def post(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = GroupCreateRequest.parse(request)
        response = GroupsService.create(user_id=request.user.id, request=payload)
        return DataResponse(data=response).as_response(status_code=status.HTTP_201_CREATED)


class GroupJoinRequestView(views.APIView):
    throttle_classes = [DefaultUserThrottle, GroupJoinThrottle]

    def post(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = GroupJoinRequest.parse(request)
        response = GroupsService.create_join_request(user_id=request.user.id, request=payload)
        return DataResponse(data=response).as_response(status_code=status.HTTP_201_CREATED)

    def delete(self, request: Request, *_: Any, **__: Any) -> Response:
        GroupsService.cancel_join_request(user_id=request.user.id)
        return GroupJoinRequestCancelledResponse().as_response()


class GroupJoinRequestResendView(views.APIView):
    def post(self, request: Request, *_: Any, **__: Any) -> Response:
        GroupsService.resend_join_request(user_id=request.user.id)
        return GroupJoinRequestResentResponse().as_response()


class GroupRemovalSeenView(views.APIView):
    def post(self, request: Request, *_: Any, **__: Any) -> Response:
        GroupsService.mark_removal_seen(user_id=request.user.id)
        return GroupRemovalSeenResponse().as_response()


class GroupRestoreView(views.APIView):
    def post(self, request: Request, *_: Any, **__: Any) -> Response:
        response = GroupsService.restore(user_id=request.user.id)
        return DataResponse(data=response).as_response()


class GroupInactiveCsvDownloadView(views.APIView):
    throttle_classes = [DownloadThrottle]

    def get(self, request: Request, *_: Any, **__: Any) -> HttpResponse:
        account_id = GroupsService.get_inactive_account_id(user_id=request.user.id)
        transactions = TransactionsService.get_list_csv_export(user_id=account_id, request=TransactionListRequest())

        dataset = TransactionUserResource(user_id=account_id).export(transactions)
        response = HttpResponse(dataset.export("csv", delimiter=";"), content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="transactions.csv"'
        response["X-Total-Transactions"] = str(len(transactions))
        return response


class GroupInvitationsListView(views.APIView):
    def get(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = PaginationRequest.parse(request, from_query_params=True)
        items, pagination = GroupsService.list_invitations(user_id=request.user.id, request=payload)
        return PaginatedDataResponse(data=items, pagination=pagination).as_response()


class GroupInvitationDetailView(views.APIView):
    def get(self, request: Request, member_id: UUID, *_: Any, **__: Any) -> Response:
        response = GroupsService.get_invitation(user_id=request.user.id, member_id=member_id)
        return DataResponse(data=response).as_response()


class GroupInvitationStatusView(views.APIView):
    def patch(self, request: Request, member_id: UUID, *_: Any, **__: Any) -> Response:
        payload = GroupInvitationDecisionRequest.parse(request)
        response = GroupsService.decide_invitation(user_id=request.user.id, member_id=member_id, request=payload)
        return DataResponse(data=response).as_response()


class GroupDetailView(views.APIView):
    def get(self, request: Request, *_: Any, **__: Any) -> Response:
        response = GroupsService.get(user_id=request.user.id)
        return DataResponse(data=response).as_response()

    def patch(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = GroupUpdateRequest.parse(request)
        response = GroupsService.update(user_id=request.user.id, request=payload)
        return DataResponse(data=response).as_response()


class GroupLeaveView(views.APIView):
    def post(self, request: Request, *_: Any, **__: Any) -> Response:
        response = GroupsService.leave(user_id=request.user.id)
        return DataResponse(data=response).as_response()


class GroupHistoryView(views.APIView):
    def get(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = PaginationRequest.parse(request, from_query_params=True)
        items, pagination = GroupsService.list_events(user_id=request.user.id, request=payload)
        return PaginatedDataResponse(data=items, pagination=pagination).as_response()


class GroupInactiveHistoryView(views.APIView):
    def get(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = PaginationRequest.parse(request, from_query_params=True)
        items, pagination = GroupsService.list_inactive_events(user_id=request.user.id, request=payload)
        return PaginatedDataResponse(data=items, pagination=pagination).as_response()


class GroupMembersListView(views.APIView):
    def get(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = GroupMemberListRequest.parse(request, from_query_params=True)
        items, pagination = GroupsService.list_members(user_id=request.user.id, request=payload)
        return PaginatedDataResponse(data=items, pagination=pagination).as_response()


class GroupMemberDetailView(views.APIView):
    def get(self, request: Request, member_id: UUID, *_: Any, **__: Any) -> Response:
        response = GroupsService.get_member(user_id=request.user.id, member_id=member_id)
        return DataResponse(data=response).as_response()

    def delete(self, request: Request, member_id: UUID, *_: Any, **__: Any) -> Response:
        GroupsService.remove_member(user_id=request.user.id, member_id=member_id)
        return GroupMemberRemovedResponse().as_response()


class GroupMemberAdminView(views.APIView):
    def post(self, request: Request, member_id: UUID, *_: Any, **__: Any) -> Response:
        GroupsService.offer_admin(user_id=request.user.id, member_id=member_id)
        return GroupAdminOfferSentResponse().as_response()


class GroupAdminOfferView(views.APIView):
    def get(self, request: Request, *_: Any, **__: Any) -> Response:
        response = GroupsService.get_admin_offer(user_id=request.user.id)
        return DataResponse(data=response).as_response()


class GroupAdminOfferStatusView(views.APIView):
    def patch(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = GroupDecisionRequest.parse(request)
        response = GroupsService.decide_admin_offer(user_id=request.user.id, request=payload)
        return DataResponse(data=response).as_response()


class GroupJoinRequestsListView(views.APIView):
    def get(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = PaginationRequest.parse(request, from_query_params=True)
        items, pagination = GroupsService.list_join_requests(user_id=request.user.id, request=payload)
        return PaginatedDataResponse(data=items, pagination=pagination).as_response()


class GroupJoinRequestDetailView(views.APIView):
    def get(self, request: Request, member_id: UUID, *_: Any, **__: Any) -> Response:
        response = GroupsService.get_join_request(user_id=request.user.id, member_id=member_id)
        return DataResponse(data=response).as_response()


class GroupJoinRequestStatusView(views.APIView):
    def patch(self, request: Request, member_id: UUID, *_: Any, **__: Any) -> Response:
        payload = GroupDecisionRequest.parse(request)
        GroupsService.decide_join_request(user_id=request.user.id, member_id=member_id, request=payload)
        return GroupRequestUpdatedResponse().as_response()


class GroupInviteView(views.APIView):
    def post(self, request: Request, *_: Any, **__: Any) -> Response:
        payload = GroupInviteRequest.parse(request)
        response = GroupsService.invite(user_id=request.user.id, request=payload)
        return DataResponse(data=response).as_response(status_code=status.HTTP_201_CREATED)
