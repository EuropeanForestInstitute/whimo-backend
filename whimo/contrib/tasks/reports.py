import logging

from celery import current_app

from whimo.analytics.reports import DailyReportService
from whimo.db.models import DailyReport

logger = logging.getLogger(__name__)


@current_app.task
def send_daily_reports() -> None:
    for report_id in DailyReport.objects.filter(is_active=True).values_list("id", flat=True):
        send_daily_report.delay(str(report_id))


@current_app.task(autoretry_for=[Exception], retry_backoff=True, max_retries=3)
def send_daily_report(report_id: str) -> None:
    report = DailyReport.objects.get(pk=report_id)
    logger.info("Sending daily report %s", report_id)
    DailyReportService.send(report)
