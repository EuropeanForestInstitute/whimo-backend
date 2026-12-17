from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from secrets import token_hex
from uuid import UUID

from django.db import IntegrityError
from django.db import transaction as db_transaction
from django.db.models import Count, F, Q, QuerySet
from django.utils import timezone

from whimo.common.schemas.base import Pagination, PaginationRequest
from whimo.common.utils import paginate_queryset
from whimo.db.enums import GadgetType
from whimo.db.enums.groups import GroupDecision, GroupEventType, GroupMemberRole, GroupMemberStatus
from whimo.db.enums.notifications import NotificationType
from whimo.db.models import Group, GroupEvent, GroupMember, Transaction, User
from whimo.groups.constants import GROUP_CODE_BYTES, GROUP_RESTORE_WINDOW
from whimo.groups.mappers.groups import GroupsMapper
from whimo.groups.schemas.dto import (
    GroupAccountStatusDTO,
    GroupAdminOfferDTO,
    GroupDTO,
    GroupEventDTO,
    GroupInactiveDTO,
    GroupInvitationDTO,
    GroupJoinRequestAdminDTO,
    GroupJoinRequestDTO,
    GroupMemberDTO,
    GroupMemberProfileDTO,
)
from whimo.groups.schemas.errors import (
    AdminOfferPendingError,
    AlreadyAdminError,
    AlreadyInGroupError,
    CannotRemoveAdminError,
    CannotRemoveSelfError,
    GroupAdminRequiredError,
    GroupNotFoundError,
    GroupUserNotFoundError,
    JoinRequestPendingError,
    LastAdminError,
    MemberNameTakenError,
    MembershipInactiveError,
    NoLongerAvailableError,
    NotGroupMemberError,
    RestoreUnavailableError,
    UserAlreadyInGroupError,
)
from whimo.groups.schemas.requests import (
    GroupCreateRequest,
    GroupDecisionRequest,
    GroupInvitationDecisionRequest,
    GroupInviteRequest,
    GroupJoinRequest,
    GroupMemberListRequest,
    GroupMemberListStatus,
    GroupUpdateRequest,
)
from whimo.notifications.services.notifications import NotificationsService
from whimo.notifications.services.notifications_push import NotificationsPushService
from whimo.transactions.services import TransactionsService

FORMER_STATUSES = (GroupMemberStatus.LEFT, GroupMemberStatus.REMOVED)
LISTED_STATUSES = (GroupMemberStatus.ACTIVE, *FORMER_STATUSES)
MEMBER_LIST_STATUSES = {
    GroupMemberListStatus.ACTIVE: ((GroupMemberStatus.ACTIVE,), "joined_at"),
    GroupMemberListStatus.INVITED: ((GroupMemberStatus.INVITED,), "-created_at"),
    GroupMemberListStatus.FORMER: (FORMER_STATUSES, "-left_at"),
}


@dataclass(slots=True)
class GroupsService:
    @staticmethod
    def get_status(user_id: UUID) -> GroupAccountStatusDTO:
        member = GroupsService._find_acting_member(user_id)
        if member and not member.join_seen_at:
            member.join_seen_at = timezone.now()
            member.save(update_fields=["updated_at", "join_seen_at"])
        join_request = GroupMember.objects.select_related("group").filter(
            user_id=user_id, status=GroupMemberStatus.REQUESTED
        )
        removal = GroupMember.objects.select_related("group").filter(
            user_id=user_id, status=GroupMemberStatus.REMOVED, removal_seen_at__isnull=True
        )
        inactive = GroupsService._find_inactive_member(user_id)

        return GroupAccountStatusDTO(
            group=GroupsService._to_dto(member) if member else None,
            member_id=member.id if member else None,
            admin_offer=GroupsService.get_admin_offer(user_id) if member and member.admin_offered_at else None,
            join_request=GroupsMapper.to_join_request_dto(request, ends_inactive_group=bool(inactive))
            if (request := join_request.first())
            else None,
            inactive_group=GroupsMapper.to_inactive_dto(inactive.group) if inactive else None,
            removal=GroupsMapper.to_removal_dto(removed) if (removed := removal.order_by("-left_at").first()) else None,
            invitations_count=GroupsService._invitations_queryset(user_id).count(),
        )

    @staticmethod
    @db_transaction.atomic
    def create(user_id: UUID, request: GroupCreateRequest) -> GroupDTO:
        GroupsService._ensure_not_in_group(user_id)
        GroupsService._cancel_join_request(user_id)

        code = token_hex(GROUP_CODE_BYTES).upper()
        while Group.objects.filter(code=code).exists():
            code = token_hex(GROUP_CODE_BYTES).upper()

        account = User.objects.create_user(  # type: ignore[attr-defined]
            username=User.objects.create_username(), password=None, is_group=True
        )
        group = Group.objects.create(code=code, name=request.group_name or None, account=account)
        member = GroupMember(
            group=group, user_id=user_id, name=request.name, role=GroupMemberRole.ADMIN, status=GroupMemberStatus.ACTIVE
        )
        GroupsService._activate(member)
        GroupEvent.objects.create(group=group, type=GroupEventType.CREATED, actor=member, group_name=group.name)
        return GroupsService._to_dto(member)

    @staticmethod
    @db_transaction.atomic
    def create_join_request(user_id: UUID, request: GroupJoinRequest) -> GroupJoinRequestDTO:
        GroupsService._ensure_not_in_group(user_id)
        if GroupMember.objects.filter(user_id=user_id, status=GroupMemberStatus.REQUESTED).exists():
            raise JoinRequestPendingError

        group = Group.objects.select_for_update().filter(code__iexact=request.code, frozen_at__isnull=True).first()
        if not group:
            raise GroupNotFoundError

        GroupsService._ensure_name_available(group, request.name)

        member = GroupMember.objects.create(
            group=group, user_id=user_id, name=request.name, status=GroupMemberStatus.REQUESTED
        )
        GroupsService._notify(
            NotificationType.GROUP_JOIN_REQUESTED, group, member.pk, GroupsService._admin_ids(group), user_id
        )
        return GroupsMapper.to_join_request_dto(
            member, ends_inactive_group=bool(GroupsService._find_inactive_member(user_id))
        )

    @staticmethod
    def cancel_join_request(user_id: UUID) -> None:
        member = GroupsService._get_join_request(user_id)
        member.status = GroupMemberStatus.CANCELLED
        member.save(update_fields=["updated_at", "status"])

    @staticmethod
    def resend_join_request(user_id: UUID) -> None:
        member = GroupsService._get_join_request(user_id)
        member.resent_at = timezone.now()
        member.save(update_fields=["updated_at", "resent_at"])
        GroupsService._notify(
            NotificationType.GROUP_JOIN_REQUESTED,
            member.group,
            member.pk,
            GroupsService._admin_ids(member.group),
            user_id,
        )

    @staticmethod
    def mark_removal_seen(user_id: UUID) -> None:
        now = timezone.now()
        GroupMember.objects.filter(
            user_id=user_id, status=GroupMemberStatus.REMOVED, removal_seen_at__isnull=True
        ).update(removal_seen_at=now, updated_at=now)

    @staticmethod
    @db_transaction.atomic
    def restore(user_id: UUID) -> GroupDTO:
        GroupsService._ensure_not_in_group(user_id)
        member = GroupsService._find_inactive_member(user_id)
        if not member:
            raise RestoreUnavailableError

        GroupsService._cancel_join_request(user_id)
        member.group.frozen_at = None
        member.group.save(update_fields=["updated_at", "frozen_at"])
        member.role = GroupMemberRole.ADMIN
        member.left_at = None
        member.join_seen_at = None
        GroupsService._activate(member, joined_at=member.joined_at)
        return GroupsService._to_dto(member)

    @staticmethod
    def list_invitations(user_id: UUID, request: PaginationRequest) -> tuple[list[GroupInvitationDTO], Pagination]:
        items, pagination = paginate_queryset(
            queryset=GroupsService._invitations_queryset(user_id).order_by("-created_at"), request=request
        )
        in_group = GroupsService._has_active_membership(user_id)
        ends_inactive_group = bool(GroupsService._find_inactive_member(user_id))
        return [GroupsMapper.to_invitation_dto(item, in_group, ends_inactive_group) for item in items], pagination

    @staticmethod
    def get_invitation(user_id: UUID, member_id: UUID) -> GroupInvitationDTO:
        try:
            member = GroupsService._invitation_details_queryset().get(
                pk=member_id, user_id=user_id, invited_by__isnull=False
            )
        except GroupMember.DoesNotExist as err:
            raise GroupNotFoundError from err

        return GroupsMapper.to_invitation_dto(
            member,
            in_group=GroupsService._has_active_membership(user_id),
            ends_inactive_group=bool(GroupsService._find_inactive_member(user_id)),
        )

    @staticmethod
    @db_transaction.atomic
    def decide_invitation(user_id: UUID, member_id: UUID, request: GroupInvitationDecisionRequest) -> GroupDTO | None:
        try:
            member = (
                GroupMember.objects.select_related("group")
                .select_for_update(of=("self", "group"))
                .get(pk=member_id, user_id=user_id, invited_by__isnull=False)
            )
        except GroupMember.DoesNotExist as err:
            raise GroupNotFoundError from err

        if member.status != GroupMemberStatus.INVITED or member.group.frozen_at:
            raise NoLongerAvailableError

        if request.status == GroupDecision.REJECTED:
            member.status = GroupMemberStatus.DECLINED
            member.save(update_fields=["updated_at", "status"])
            return None

        GroupsService._ensure_not_in_group(user_id)
        GroupsService._cancel_join_request(user_id)
        member.name = request.name or ""
        GroupsService._ensure_name_available(member.group, member.name)
        GroupsService._activate(member)
        GroupEvent.objects.create(group=member.group, type=GroupEventType.JOINED, actor=member)
        return GroupsService._to_dto(member)

    @staticmethod
    def get(user_id: UUID) -> GroupDTO:
        return GroupsService._to_dto(GroupsService._get_acting_member(user_id))

    @staticmethod
    @db_transaction.atomic
    def update(user_id: UUID, request: GroupUpdateRequest) -> GroupDTO:
        admin = GroupsService._get_admin_member(user_id)
        admin.group.name = request.group_name or None
        admin.group.save(update_fields=["updated_at", "name"])
        GroupEvent.objects.create(
            group=admin.group, type=GroupEventType.RENAMED, actor=admin, group_name=admin.group.name
        )
        return GroupsService._to_dto(admin)

    @staticmethod
    @db_transaction.atomic
    def leave(user_id: UUID) -> GroupInactiveDTO | None:
        member = GroupsService._get_acting_member(user_id)
        group = Group.objects.select_for_update().get(pk=member.group_id)
        others = GroupMember.objects.filter(group=group, status=GroupMemberStatus.ACTIVE).exclude(pk=member.pk)

        if member.role == GroupMemberRole.ADMIN and others.exists() and not others.filter(role=GroupMemberRole.ADMIN):
            raise LastAdminError

        now = timezone.now()
        GroupsService._close(member, GroupMemberStatus.LEFT, now)
        GroupEvent.objects.create(group=group, type=GroupEventType.LEFT, actor=member)
        if others.exists():
            return None

        group.frozen_at = now
        group.save(update_fields=["updated_at", "frozen_at"])
        GroupsService._notify(NotificationType.GROUP_INACTIVE, group, member.pk, [user_id])
        return GroupsMapper.to_inactive_dto(group)

    @staticmethod
    def list_events(user_id: UUID, request: PaginationRequest) -> tuple[list[GroupEventDTO], Pagination]:
        return GroupsService._list_events(GroupsService._get_acting_member(user_id).group, request)

    @staticmethod
    def list_inactive_events(user_id: UUID, request: PaginationRequest) -> tuple[list[GroupEventDTO], Pagination]:
        return GroupsService._list_events(GroupsService._get_inactive_member(user_id).group, request)

    @staticmethod
    def _list_events(group: Group, request: PaginationRequest) -> tuple[list[GroupEventDTO], Pagination]:
        queryset = GroupEvent.objects.select_related("actor__user", "member__user").filter(group=group)
        items, pagination = paginate_queryset(queryset=queryset.order_by("-created_at"), request=request)
        return GroupsMapper.to_event_dto_list(items), pagination

    @staticmethod
    def list_members(user_id: UUID, request: GroupMemberListRequest) -> tuple[list[GroupMemberDTO], Pagination]:
        viewer = GroupsService._get_acting_member(user_id)
        statuses, ordering = MEMBER_LIST_STATUSES[request.status]
        queryset = GroupMember.objects.select_related("user").filter(group=viewer.group, status__in=statuses)

        if search := request.search:
            queryset = queryset.filter(Q(user__username__icontains=search) | Q(name__icontains=search))

        items, pagination = paginate_queryset(queryset=queryset.order_by(ordering), request=request)
        return GroupsMapper.to_member_dto_list(items, is_admin=viewer.role == GroupMemberRole.ADMIN), pagination

    @staticmethod
    def get_member(user_id: UUID, member_id: UUID) -> GroupMemberProfileDTO:
        group = GroupsService._get_acting_member(user_id).group
        try:
            member = (
                GroupMember.objects.select_related("user")
                .prefetch_related(User.objects.generate_prefetch_gadgets("user__"))
                .get(pk=member_id, group=group, status__in=LISTED_STATUSES)
            )
        except GroupMember.DoesNotExist as err:
            raise GroupNotFoundError from err

        transactions_count = Transaction.objects.filter(
            Q(buyer_id=group.account_id) | Q(seller_id=group.account_id),
            created_by_id=member.user_id,
        ).count()
        return GroupsMapper.to_member_profile_dto(member, transactions_count=transactions_count)

    @staticmethod
    def remove_member(user_id: UUID, member_id: UUID) -> None:
        admin = GroupsService._get_admin_member(user_id)
        member = GroupsService._get_active_member(admin.group, member_id)
        if member.pk == admin.pk:
            raise CannotRemoveSelfError
        if member.role == GroupMemberRole.ADMIN:
            raise CannotRemoveAdminError

        GroupsService._close(member, GroupMemberStatus.REMOVED, timezone.now())
        GroupEvent.objects.create(group=admin.group, type=GroupEventType.REMOVED, actor=admin, member=member)
        GroupsService._notify(NotificationType.GROUP_REMOVED, admin.group, member.pk, [member.user_id], user_id)

    @staticmethod
    def offer_admin(user_id: UUID, member_id: UUID) -> None:
        admin = GroupsService._get_admin_member(user_id)
        member = GroupsService._get_active_member(admin.group, member_id)
        if member.role == GroupMemberRole.ADMIN:
            raise AlreadyAdminError
        if member.admin_offered_at:
            raise AdminOfferPendingError

        member.admin_offered_by = admin
        member.admin_offered_at = timezone.now()
        member.save(update_fields=["updated_at", "admin_offered_by", "admin_offered_at"])
        GroupsService._notify(
            NotificationType.GROUP_ADMIN_OFFERED,
            admin.group,
            member.pk,
            [member.user_id],
            user_id,
        )

    @staticmethod
    def get_admin_offer(user_id: UUID) -> GroupAdminOfferDTO:
        member = GroupsService._get_acting_member(user_id)
        if not member.admin_offered_by:
            raise GroupNotFoundError

        return GroupsMapper.to_admin_offer_dto(member, GroupsService._get_counts(member.group)["members_count"])

    @staticmethod
    @db_transaction.atomic
    def decide_admin_offer(user_id: UUID, request: GroupDecisionRequest) -> GroupDTO:
        member = GroupsService._get_acting_member(user_id, for_update=True)
        if not member.admin_offered_by:
            raise GroupNotFoundError

        if request.status == GroupDecision.ACCEPTED:
            member.role = GroupMemberRole.ADMIN
            GroupEvent.objects.create(
                group=member.group, type=GroupEventType.MADE_ADMIN, actor=member.admin_offered_by, member=member
            )

        member.admin_offered_by = None
        member.admin_offered_at = None
        member.save(update_fields=["updated_at", "role", "admin_offered_by", "admin_offered_at"])
        return GroupsService._to_dto(member)

    @staticmethod
    def list_join_requests(
        user_id: UUID, request: PaginationRequest
    ) -> tuple[list[GroupJoinRequestAdminDTO], Pagination]:
        group = GroupsService._get_admin_member(user_id).group
        queryset = GroupMember.objects.select_related("user").filter(group=group, status=GroupMemberStatus.REQUESTED)
        items, pagination = paginate_queryset(queryset=queryset.order_by("created_at"), request=request)
        return GroupsMapper.to_join_request_admin_dto_list(items), pagination

    @staticmethod
    def get_join_request(user_id: UUID, member_id: UUID) -> GroupJoinRequestAdminDTO:
        group = GroupsService._get_admin_member(user_id).group
        try:
            member = (
                GroupMember.objects.select_related("user")
                .prefetch_related(User.objects.generate_prefetch_gadgets("user__"))
                .get(pk=member_id, group=group, invited_by__isnull=True)
            )
        except GroupMember.DoesNotExist as err:
            raise GroupNotFoundError from err

        if member.status == GroupMemberStatus.REQUESTED and not member.seen_at:
            member.seen_at = timezone.now()
            member.save(update_fields=["updated_at", "seen_at"])

        return GroupsMapper.to_join_request_admin_dto(member, with_contacts=True)

    @staticmethod
    @db_transaction.atomic
    def decide_join_request(user_id: UUID, member_id: UUID, request: GroupDecisionRequest) -> None:
        group = GroupsService._get_admin_member(user_id).group
        try:
            member = GroupMember.objects.select_for_update().get(pk=member_id, group=group, invited_by__isnull=True)
        except GroupMember.DoesNotExist as err:
            raise GroupNotFoundError from err

        if member.status != GroupMemberStatus.REQUESTED:
            raise NoLongerAvailableError

        if request.status == GroupDecision.ACCEPTED:
            GroupsService._activate(member, seen=False)
            GroupEvent.objects.create(group=group, type=GroupEventType.JOINED, actor=member)
            notification_type = NotificationType.GROUP_JOIN_ACCEPTED
        else:
            member.status = GroupMemberStatus.DECLINED
            member.save(update_fields=["updated_at", "status"])
            notification_type = NotificationType.GROUP_JOIN_REJECTED

        GroupsService._notify(notification_type, group, member.pk, [member.user_id], user_id)

    @staticmethod
    def invite(user_id: UUID, request: GroupInviteRequest) -> GroupMemberDTO:
        admin = GroupsService._get_admin_member(user_id)
        contact = request.contact if request.gadget_type else None
        if contact:
            invitee = User.objects.filter(
                gadgets__type=request.gadget_type, gadgets__identifier=contact, gadgets__is_verified=True
            ).first()
        else:
            invitee = User.objects.filter(username=request.identifier, is_deleted=False, is_group=False).first()
            if not invitee:
                raise GroupUserNotFoundError

        conflict = Q(status=GroupMemberStatus.INVITED, invited_contact=contact) if contact else Q(pk__in=[])
        if invitee:
            conflict |= Q(user=invitee, status__in=(GroupMemberStatus.ACTIVE, GroupMemberStatus.INVITED))
        if GroupMember.objects.filter(conflict, group=admin.group).exists():
            raise UserAlreadyInGroupError

        member = GroupMember.objects.create(
            group=admin.group,
            user=invitee,
            invited_contact=contact,
            invited_by=admin,
            status=GroupMemberStatus.INVITED,
        )
        if invitee:
            GroupsService._notify(NotificationType.GROUP_INVITED, admin.group, member.pk, [invitee.id], user_id)
        elif request.gadget_type == GadgetType.EMAIL:
            TransactionsService._send_invite_email(contact)  # type: ignore[arg-type]
        else:
            TransactionsService._send_invite_sms(contact)  # type: ignore[arg-type]

        return GroupsMapper.to_member_dto(member, is_admin=True)

    @staticmethod
    def get_inactive_account_id(user_id: UUID) -> UUID:
        return GroupsService._get_inactive_member(user_id).group.account_id

    @staticmethod
    def resolve_account_id(user: User, client_created_at: datetime | None) -> UUID:
        if not client_created_at:
            return user.acting_id

        memberships = GroupMember.objects.select_related("group").filter(user=user, joined_at__isnull=False)
        member = (
            memberships.filter(join_seen_at__lte=client_created_at)
            .filter(Q(left_at__isnull=True) | Q(left_at__gte=client_created_at))
            .order_by("-joined_at")
            .first()
        )
        if member:
            return member.group.account_id

        removal = memberships.filter(
            status=GroupMemberStatus.REMOVED, left_at__lt=client_created_at, removal_seen_at__isnull=True
        ).first()
        if removal:
            raise MembershipInactiveError(left_at=removal.left_at)  # type: ignore[arg-type]

        return user.id

    @staticmethod
    def ensure_can_download(user_id: UUID) -> None:
        if GroupMember.objects.filter(
            user_id=user_id, status=GroupMemberStatus.ACTIVE, role=GroupMemberRole.MEMBER
        ).exists():
            raise GroupAdminRequiredError

    @staticmethod
    def mark_synced(user: User) -> None:
        if user.acting_id == user.id:
            return

        GroupMember.objects.filter(user_id=user.id, status=GroupMemberStatus.ACTIVE).update(
            last_synced_at=timezone.now()
        )

    @staticmethod
    def attach_invitations(user_id: UUID, contact: str) -> None:
        GroupMember.objects.filter(user__isnull=True, invited_contact=contact, status=GroupMemberStatus.INVITED).update(
            user_id=user_id, updated_at=timezone.now()
        )

    @staticmethod
    def _notify(
        notification_type: NotificationType,
        group: Group,
        member_id: UUID,
        received_by_ids: Sequence[UUID | None],
        created_by_id: UUID | None = None,
    ) -> None:
        notifications = NotificationsService.create_from_group(
            notification_type=notification_type,
            group=group,
            member_id=member_id,
            received_by_ids=[received_by_id for received_by_id in received_by_ids if received_by_id],
            created_by_id=created_by_id,
        )
        NotificationsPushService.send_push([notification.id for notification in notifications])

    @staticmethod
    def _to_dto(member: GroupMember) -> GroupDTO:
        return GroupsMapper.to_dto(member, GroupsService._get_counts(member.group))

    @staticmethod
    def _get_counts(group: Group) -> dict[str, int]:
        return GroupMember.objects.filter(group=group).aggregate(
            members_count=Count("pk", filter=Q(status=GroupMemberStatus.ACTIVE)),
            join_requests_count=Count("pk", filter=Q(status=GroupMemberStatus.REQUESTED)),
            unseen_join_requests_count=Count("pk", filter=Q(status=GroupMemberStatus.REQUESTED, seen_at__isnull=True)),
            invitations_count=Count("pk", filter=Q(status=GroupMemberStatus.INVITED)),
        )

    @staticmethod
    def _admin_ids(group: Group) -> list[UUID]:
        return list(
            GroupMember.objects.filter(
                group=group, status=GroupMemberStatus.ACTIVE, role=GroupMemberRole.ADMIN
            ).values_list("user_id", flat=True)
        )

    @staticmethod
    def _ensure_name_available(group: Group, name: str) -> None:
        if GroupMember.objects.filter(
            group=group, name__iexact=name, status__in=(GroupMemberStatus.ACTIVE, GroupMemberStatus.REQUESTED)
        ).exists():
            raise MemberNameTakenError

    @staticmethod
    def _invitation_details_queryset() -> QuerySet[GroupMember]:
        return GroupMember.objects.select_related("group", "invited_by__user").annotate(
            members_count=Count("group__members", filter=Q(group__members__status=GroupMemberStatus.ACTIVE))
        )

    @staticmethod
    def _invitations_queryset(user_id: UUID) -> QuerySet[GroupMember]:
        return GroupsService._invitation_details_queryset().filter(
            user_id=user_id, status=GroupMemberStatus.INVITED, group__frozen_at__isnull=True
        )

    @staticmethod
    def _find_acting_member(user_id: UUID, for_update: bool = False) -> GroupMember | None:
        queryset = GroupMember.objects.select_related("group", "admin_offered_by__user")
        if for_update:
            queryset = queryset.select_for_update(of=("self", "group"))
        return queryset.filter(user_id=user_id, status=GroupMemberStatus.ACTIVE).first()

    @staticmethod
    def _get_acting_member(user_id: UUID, for_update: bool = False) -> GroupMember:
        member = GroupsService._find_acting_member(user_id, for_update)
        if not member:
            raise NotGroupMemberError

        return member

    @staticmethod
    def _get_admin_member(user_id: UUID) -> GroupMember:
        member = GroupsService._get_acting_member(user_id)
        if member.role != GroupMemberRole.ADMIN:
            raise GroupAdminRequiredError

        return member

    @staticmethod
    def _get_active_member(group: Group, member_id: UUID) -> GroupMember:
        try:
            return GroupMember.objects.get(pk=member_id, group=group, status=GroupMemberStatus.ACTIVE)
        except GroupMember.DoesNotExist as err:
            raise GroupNotFoundError from err

    @staticmethod
    def _get_join_request(user_id: UUID) -> GroupMember:
        member = (
            GroupMember.objects.select_related("group")
            .filter(user_id=user_id, status=GroupMemberStatus.REQUESTED)
            .first()
        )
        if not member:
            raise GroupNotFoundError

        return member

    @staticmethod
    def _find_inactive_member(user_id: UUID) -> GroupMember | None:
        member = (
            GroupMember.objects.select_related("group")
            .filter(
                user_id=user_id,
                status=GroupMemberStatus.LEFT,
                left_at=F("group__frozen_at"),
                left_at__gt=timezone.now() - GROUP_RESTORE_WINDOW,
            )
            .order_by("-left_at")
            .first()
        )
        if not member or GroupMember.objects.filter(user_id=user_id, joined_at__gt=member.left_at).exists():
            return None

        return member

    @staticmethod
    def _get_inactive_member(user_id: UUID) -> GroupMember:
        member = GroupsService._find_inactive_member(user_id)
        if not member:
            raise RestoreUnavailableError

        return member

    @staticmethod
    def _has_active_membership(user_id: UUID) -> bool:
        return GroupMember.objects.filter(user_id=user_id, status=GroupMemberStatus.ACTIVE).exists()

    @staticmethod
    def _ensure_not_in_group(user_id: UUID) -> None:
        if GroupsService._has_active_membership(user_id):
            raise AlreadyInGroupError

    @staticmethod
    def _cancel_join_request(user_id: UUID) -> None:
        GroupMember.objects.filter(user_id=user_id, status=GroupMemberStatus.REQUESTED).update(
            status=GroupMemberStatus.CANCELLED, updated_at=timezone.now()
        )

    @staticmethod
    def _activate(member: GroupMember, joined_at: datetime | None = None, seen: bool = True) -> None:
        now = timezone.now()
        member.status = GroupMemberStatus.ACTIVE
        member.joined_at = joined_at or now
        if seen and not member.join_seen_at:
            member.join_seen_at = now
        try:
            with db_transaction.atomic():
                member.save()
        except IntegrityError as err:
            raise AlreadyInGroupError from err

    @staticmethod
    def _close(member: GroupMember, status: GroupMemberStatus, left_at: datetime) -> None:
        member.status = status
        member.left_at = left_at
        member.admin_offered_by = None
        member.admin_offered_at = None
        member.save(update_fields=["updated_at", "status", "left_at", "admin_offered_by", "admin_offered_at"])
