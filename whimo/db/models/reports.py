from django.db import models
from django.utils.translation import gettext_lazy as _

from whimo.db.models import BaseModel


class DailyReport(BaseModel):
    name = models.CharField(
        max_length=255,
        help_text=_("Name of the report, used in the email subject"),
    )
    recipients = models.TextField(
        help_text=_("Email addresses the report is sent to, one per line"),
    )
    identifiers = models.TextField(
        blank=True,
        default="",
        help_text=_("Phone numbers or emails of the users the report covers, one per line"),
    )
    start_date = models.DateField(
        help_text=_("Date the totals are counted from"),
    )
    is_active = models.BooleanField(
        default=True,
        help_text=_("Only active reports are sent every day"),
    )

    class Meta:
        db_table = "daily_reports"
        verbose_name = _("Daily Report")
        verbose_name_plural = _("Daily Reports")
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name
