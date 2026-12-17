from django.contrib import admin, messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.utils.safestring import SafeString
from django.utils.translation import gettext_lazy as _
from unfold.admin import ModelAdmin
from unfold.decorators import action, display

from whimo.analytics.reports import DailyReportService
from whimo.contrib.tasks.reports import send_daily_report
from whimo.contrib.utils import colored_text, get_admin_url
from whimo.db.models import DailyReport


@admin.register(DailyReport)
class DailyReportAdmin(ModelAdmin):
    list_display = ("short_id", "name", "start_date", "is_active")
    search_fields = ("name",)
    ordering = ("name",)
    actions_detail = ("send_now",)  # type: ignore

    fieldsets = (
        (_("Daily Report"), {"fields": ("name", "recipients", "start_date", "is_active")}),
        (_("Users"), {"fields": ("identifiers", "not_registered")}),
        (_("Metadata"), {"fields": ("id", "created_at", "updated_at")}),
    )

    readonly_fields = ("id", "not_registered", "created_at", "updated_at")

    @display(description="ID", ordering="id")
    def short_id(self, obj: DailyReport) -> SafeString | None:
        return colored_text(obj.short_id)

    @display(description="Not registered yet")
    def not_registered(self, obj: DailyReport) -> str:
        users = DailyReportService.match_users(obj)
        return ", ".join(identifier for identifier, user in users.items() if user is None) or "-"

    @action(description="Send now")
    def send_now(self, request: HttpRequest, object_id: str) -> HttpResponse:
        send_daily_report.delay(object_id)
        messages.success(request, "The report is being sent.")
        return redirect(get_admin_url(DailyReport, "change", args=(object_id,)))
