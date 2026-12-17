from typing import Any

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils.safestring import SafeString
from django.utils.translation import gettext_lazy as _
from django_stubs_ext import StrPromise
from simple_history.admin import SimpleHistoryAdmin
from unfold.admin import ModelAdmin, TabularInline
from unfold.contrib.filters.admin import RadioFilter
from unfold.decorators import display

from whimo.contrib.utils import ReadOnlyAdminMixin, change_link_with_icon, colored_text
from whimo.db.models import Group, GroupEvent, GroupMember


class GroupStatusFilter(RadioFilter):
    title = _("status")
    parameter_name = "status"

    def lookups(self, *__: Any) -> tuple[tuple[str, StrPromise], ...]:
        return (("active", _("Active")), ("inactive", _("Inactive")))

    def queryset(self, _: HttpRequest, queryset: QuerySet) -> QuerySet:
        if not self.value():
            return queryset
        return queryset.filter(frozen_at__isnull=self.value() == "active")


class GroupMemberInline(ReadOnlyAdminMixin, TabularInline):
    model = GroupMember
    fk_name = "group"
    extra = 0
    fields = ("user_link", "name", "role", "status", "joined_at", "left_at", "last_synced_at")
    readonly_fields = ("user_link",)
    ordering = ("status", "joined_at")

    tab = True
    hide_title = True

    def get_queryset(self, request: HttpRequest) -> QuerySet[GroupMember]:
        return super().get_queryset(request).select_related("user")

    @display(description="User", label=True)
    def user_link(self, obj: GroupMember) -> SafeString | None:
        return change_link_with_icon(obj.user)


class GroupEventInline(ReadOnlyAdminMixin, TabularInline):
    model = GroupEvent
    extra = 0
    fields = ("type", "actor_name", "member_name", "group_name", "created_at")
    readonly_fields = ("actor_name", "member_name", "created_at")
    ordering = ("-created_at",)

    tab = True
    hide_title = True

    def get_queryset(self, request: HttpRequest) -> QuerySet[GroupEvent]:
        return super().get_queryset(request).select_related("actor", "member")

    @display(description="Actor")
    def actor_name(self, obj: GroupEvent) -> str:
        return obj.actor.name

    @display(description="Member")
    def member_name(self, obj: GroupEvent) -> str | None:
        return obj.member.name if obj.member else None


@admin.register(Group)
class GroupAdmin(ModelAdmin, SimpleHistoryAdmin):
    list_display = ("short_id", "code", "name", "account_link", "status", "created_at")
    list_filter = (GroupStatusFilter,)
    list_filter_submit = True
    list_select_related = ("account",)
    search_fields = ("id", "code", "name", "members__name", "members__user__username")
    ordering = ("-created_at",)

    fieldsets = (
        (_("Group"), {"fields": ("code", "name", "account", "frozen_at")}),
        (_("Metadata"), {"fields": ("id", "created_at", "updated_at")}),
    )

    readonly_fields = ("id", "code", "account", "frozen_at", "created_at", "updated_at")
    inlines = (GroupMemberInline, GroupEventInline)

    def has_add_permission(self, _: HttpRequest) -> bool:
        return False

    def has_delete_permission(self, _: HttpRequest, __: Group | None = None) -> bool:
        return False

    @display(description="ID", ordering="id")
    def short_id(self, obj: Group) -> SafeString | None:
        return colored_text(obj.short_id)

    @display(description="Account", ordering="account__id", label=True)
    def account_link(self, obj: Group) -> SafeString | None:
        return change_link_with_icon(obj.account)

    @display(description="Status", label={"Active": "success", "Inactive": "warning"})
    def status(self, obj: Group) -> str:
        return "Inactive" if obj.frozen_at else "Active"
