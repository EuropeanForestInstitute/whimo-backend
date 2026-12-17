from django.db import models
from django.utils.translation import gettext_lazy as _
from simple_history.models import HistoricalRecords

from whimo.db.enums.groups import GroupEventType, GroupMemberRole, GroupMemberStatus
from whimo.db.models import BaseModel


class Group(BaseModel):
    code = models.CharField(
        max_length=16,
        unique=True,
        help_text=_("Code used to request joining the group"),
    )
    name = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text=_("Name of the group, optional and not unique"),
    )
    account = models.OneToOneField(
        "db.User",
        on_delete=models.PROTECT,
        related_name="group",
        help_text=_("Account the members act as while they are in the group"),
    )
    frozen_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("When the last member left and the group became inactive"),
    )

    history = HistoricalRecords(
        excluded_fields=(
            "pk",
            "created_at",
            "updated_at",
        ),
        table_name="groups_history",
    )

    class Meta:
        db_table = "groups"
        verbose_name = _("Group")
        verbose_name_plural = _("Groups")
        ordering = ("-created_at",)


class GroupMember(BaseModel):
    group = models.ForeignKey(
        Group,
        on_delete=models.PROTECT,
        related_name="members",
        help_text=_("Group of this membership"),
    )
    user = models.ForeignKey(
        "db.User",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="memberships",
        help_text=_("Member of the group, empty until an invitation sent to a contact is accepted"),
    )
    invited_contact = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text=_("Email or phone the invitation was sent to"),
    )
    name = models.CharField(
        max_length=255,
        blank=True,
        help_text=_("Name of the member in this group"),
    )
    role = models.CharField(
        max_length=10,
        choices=[(item.value, item.name) for item in GroupMemberRole],
        default=GroupMemberRole.MEMBER,
        help_text=_("Role of the member in the group"),
    )
    status = models.CharField(
        max_length=10,
        choices=[(item.value, item.name) for item in GroupMemberStatus],
        help_text=_("Status of the membership"),
    )
    invited_by = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text=_("Admin who invited the member"),
    )
    joined_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("When the member joined the group"),
    )
    join_seen_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("When the member learned they joined the group"),
    )
    left_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("When the member left the group or was removed"),
    )
    admin_offered_by = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text=_("Admin who offered the member to become an admin"),
    )
    admin_offered_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("When the pending admin offer was sent"),
    )
    resent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("When the join request was last sent to the admins again"),
    )
    seen_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("When an admin first opened the join request"),
    )
    removal_seen_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("When the removed member saw the removal"),
    )
    last_synced_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=_("When the member last uploaded a transaction or loaded the group transactions"),
    )

    history = HistoricalRecords(
        excluded_fields=(
            "pk",
            "created_at",
            "updated_at",
            "last_synced_at",
        ),
        table_name="group_members_history",
    )

    class Meta:
        db_table = "group_members"
        verbose_name = _("Group Member")
        verbose_name_plural = _("Group Members")
        ordering = ("-created_at",)
        constraints = (
            models.UniqueConstraint(
                fields=("user",),
                condition=models.Q(status=GroupMemberStatus.ACTIVE),
                name="group_member_user_single_active_unique",
            ),
            models.CheckConstraint(
                condition=models.Q(user__isnull=False) | models.Q(invited_contact__isnull=False),
                name="group_member_user_or_invited_contact",
            ),
        )


class GroupEvent(BaseModel):
    group = models.ForeignKey(
        Group,
        on_delete=models.PROTECT,
        related_name="events",
        help_text=_("Group the event happened in"),
    )
    type = models.CharField(
        max_length=10,
        choices=[(item.value, item.name) for item in GroupEventType],
        help_text=_("Type of the event"),
    )
    actor = models.ForeignKey(
        GroupMember,
        on_delete=models.PROTECT,
        related_name="+",
        help_text=_("Member who did it"),
    )
    member = models.ForeignKey(
        GroupMember,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text=_("Member removed or made admin"),
    )
    group_name = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text=_("Name of the group after the event"),
    )

    class Meta:
        db_table = "group_events"
        verbose_name = _("Group Event")
        verbose_name_plural = _("Group Events")
        ordering = ("-created_at",)
