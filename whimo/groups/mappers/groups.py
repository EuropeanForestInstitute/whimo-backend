from dataclasses import dataclass
from datetime import datetime
from typing import cast

from whimo.db.enums import GadgetType
from whimo.db.enums.groups import GroupEventType, GroupMemberRole, GroupMemberStatus
from whimo.db.models import Group, GroupEvent, GroupMember, User
from whimo.groups.constants import GROUP_RESTORE_WINDOW
from whimo.groups.schemas.dto import (
    GroupAdminOfferDTO,
    GroupDTO,
    GroupEventDTO,
    GroupInactiveDTO,
    GroupInvitationBlockedReason,
    GroupInvitationDTO,
    GroupJoinRequestAdminDTO,
    GroupJoinRequestDTO,
    GroupMemberDTO,
    GroupMemberProfileDTO,
    GroupPersonDTO,
    GroupRefDTO,
    GroupRemovalDTO,
    GroupStatus,
    GroupSummaryDTO,
)


@dataclass(slots=True)
class GroupsMapper:
    @staticmethod
    def to_ref_dto(group: Group) -> GroupRefDTO:
        return GroupRefDTO(code=group.code, name=group.name)

    @staticmethod
    def to_summary_dto(group: Group, members_count: int) -> GroupSummaryDTO:
        return GroupSummaryDTO(
            code=group.code, name=group.name, created_at=group.created_at, members_count=members_count
        )

    @staticmethod
    def to_person_dto(member: GroupMember) -> GroupPersonDTO:
        return GroupPersonDTO(username=member.user.username if member.user else "", name=member.name or None)

    @staticmethod
    def to_dto(member: GroupMember, counts: dict[str, int]) -> GroupDTO:
        is_admin = member.role == GroupMemberRole.ADMIN
        return GroupDTO(
            **GroupsMapper.to_summary_dto(member.group, counts["members_count"]).model_dump(),
            id=member.group.id,
            status=GroupStatus.INACTIVE if member.group.frozen_at else GroupStatus.ACTIVE,
            is_admin=is_admin,
            join_requests_count=counts["join_requests_count"] if is_admin else None,
            unseen_join_requests_count=counts["unseen_join_requests_count"] if is_admin else None,
            invitations_count=counts["invitations_count"],
        )

    @staticmethod
    def to_admin_offer_dto(member: GroupMember, members_count: int) -> GroupAdminOfferDTO:
        return GroupAdminOfferDTO(
            group=GroupsMapper.to_summary_dto(member.group, members_count),
            offered_by=GroupsMapper.to_person_dto(member.admin_offered_by),  # type: ignore[arg-type]
            offered_at=member.admin_offered_at,  # type: ignore[arg-type]
        )

    @staticmethod
    def to_join_request_dto(member: GroupMember, ends_inactive_group: bool) -> GroupJoinRequestDTO:
        return GroupJoinRequestDTO(
            id=member.id,
            group=GroupsMapper.to_ref_dto(member.group),
            name=member.name,
            created_at=member.created_at,
            resent_at=member.resent_at,
            ends_inactive_group=ends_inactive_group,
        )

    @staticmethod
    def to_inactive_dto(group: Group) -> GroupInactiveDTO:
        inactive_since = cast(datetime, group.frozen_at)
        return GroupInactiveDTO(
            group=GroupsMapper.to_ref_dto(group),
            inactive_since=inactive_since,
            restorable_until=inactive_since + GROUP_RESTORE_WINDOW,
        )

    @staticmethod
    def to_removal_dto(member: GroupMember) -> GroupRemovalDTO:
        return GroupRemovalDTO(group=GroupsMapper.to_ref_dto(member.group), removed_at=member.left_at)  # type: ignore[arg-type]

    @staticmethod
    def to_member_dto(member: GroupMember, is_admin: bool) -> GroupMemberDTO:
        user = None if member.status == GroupMemberStatus.INVITED and member.invited_contact else member.user
        return GroupMemberDTO(
            id=member.id,
            user_id=user.id if user else None,
            username=user.username if user else None,
            name=member.name or None,
            invited_contact=member.invited_contact if is_admin else None,
            is_admin=member.role == GroupMemberRole.ADMIN,
            admin_offered_at=member.admin_offered_at,
            status=GroupMemberStatus(member.status),
            created_at=member.created_at,
            joined_at=member.joined_at,
        )

    @staticmethod
    def to_member_dto_list(members: list[GroupMember], is_admin: bool) -> list[GroupMemberDTO]:
        return [GroupsMapper.to_member_dto(member, is_admin) for member in members]

    @staticmethod
    def to_member_profile_dto(member: GroupMember, transactions_count: int) -> GroupMemberProfileDTO:
        return GroupMemberProfileDTO(
            **GroupsMapper.to_member_dto(member, is_admin=False).model_dump(),
            email=GroupsMapper._get_contact(member.user, GadgetType.EMAIL),
            phone=GroupsMapper._get_contact(member.user, GadgetType.PHONE),
            transactions_count=transactions_count,
            last_synced_at=member.last_synced_at,
        )

    @staticmethod
    def to_join_request_admin_dto(member: GroupMember, with_contacts: bool) -> GroupJoinRequestAdminDTO:
        return GroupJoinRequestAdminDTO(
            **GroupsMapper.to_member_dto(member, is_admin=True).model_dump(),
            is_seen=member.seen_at is not None,
            is_available=member.status == GroupMemberStatus.REQUESTED,
            email=GroupsMapper._get_contact(member.user, GadgetType.EMAIL) if with_contacts else None,
            phone=GroupsMapper._get_contact(member.user, GadgetType.PHONE) if with_contacts else None,
        )

    @staticmethod
    def to_join_request_admin_dto_list(members: list[GroupMember]) -> list[GroupJoinRequestAdminDTO]:
        return [GroupsMapper.to_join_request_admin_dto(member, with_contacts=False) for member in members]

    @staticmethod
    def to_invitation_dto(member: GroupMember, in_group: bool, ends_inactive_group: bool) -> GroupInvitationDTO:
        blocked_reason = None
        if member.status != GroupMemberStatus.INVITED or member.group.frozen_at:
            blocked_reason = GroupInvitationBlockedReason.NO_LONGER_AVAILABLE
        elif in_group:
            blocked_reason = GroupInvitationBlockedReason.IN_GROUP

        return GroupInvitationDTO(
            id=member.id,
            group=GroupsMapper.to_summary_dto(member.group, member.members_count),  # type: ignore[attr-defined]
            invited_by=GroupsMapper.to_person_dto(member.invited_by),  # type: ignore[arg-type]
            created_at=member.created_at,
            status=GroupMemberStatus(member.status),
            can_accept=blocked_reason is None,
            blocked_reason=blocked_reason,
            ends_inactive_group=ends_inactive_group,
        )

    @staticmethod
    def to_event_dto(event: GroupEvent) -> GroupEventDTO:
        return GroupEventDTO(
            id=event.id,
            type=GroupEventType(event.type),
            created_at=event.created_at,
            actor=GroupsMapper.to_person_dto(event.actor),
            member=GroupsMapper.to_person_dto(event.member) if event.member else None,
            group_name=event.group_name,
        )

    @staticmethod
    def to_event_dto_list(events: list[GroupEvent]) -> list[GroupEventDTO]:
        return [GroupsMapper.to_event_dto(event) for event in events]

    @staticmethod
    def _get_contact(user: User | None, gadget_type: GadgetType) -> str | None:
        if not user:
            return None
        return next((gadget.identifier for gadget in user.gadgets_list if gadget.type == gadget_type), None)
