from datetime import date
from decimal import Decimal
from io import BytesIO
from uuid import UUID

import tablib
from django.conf import settings
from django.core.mail import EmailMessage
from django.db.models import Q, QuerySet, Sum
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

from whimo.common.validators.auth import normalize_email, normalize_phone
from whimo.db.enums import TransactionStatus
from whimo.db.enums.transactions import TransactionTraceability
from whimo.db.models import Balance, DailyReport, Gadget, Transaction, User
from whimo.transactions.export.resources import TransactionAdminResource

SIERRA_LEONE_CODE = "232"
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class DailyReportService:
    @staticmethod
    def send(report: DailyReport) -> None:
        day = timezone.now().date()
        users = DailyReportService.match_users(report)
        summary = DailyReportService.summary(report, users, day)

        message = EmailMessage(
            subject=f"{report.name}: {day:%d %b %Y}",
            body=f"{report.name} for {day:%d %b %Y} (UTC), totals since {report.start_date:%d %b %Y}.",
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=DailyReportService._lines(report.recipients),
        )
        message.attach(
            f"report-{day}.xlsx",
            DailyReportService._build_xlsx(report, users, summary),
            XLSX_CONTENT_TYPE,
        )
        message.attach(f"report-{day}.pdf", DailyReportService._build_pdf(report, day, summary), "application/pdf")
        message.send(fail_silently=False)

    @staticmethod
    def match_users(report: DailyReport) -> dict[str, User | None]:
        identifiers = {
            line: DailyReportService._normalize(line) for line in DailyReportService._lines(report.identifiers)
        }
        gadgets = Gadget.objects.filter(identifier__in=identifiers.values(), user__is_deleted=False).select_related(
            "user",
        )
        users = {gadget.identifier: gadget.user for gadget in gadgets}
        return {line: users.get(identifier) for line, identifier in identifiers.items()}

    @staticmethod
    def summary(
        report: DailyReport,
        users: dict[str, User | None],
        day: date,
    ) -> list[tuple[str, int | Decimal, int | Decimal]]:
        user_ids = [user.id for user in users.values() if user]
        today = DailyReportService._period_stats(user_ids, day)
        total = DailyReportService._period_stats(user_ids, report.start_date)
        return [
            ("Users in the list", len(users), len(users)),
            ("Registered users", len(user_ids), len(user_ids)),
            *((name, today.get(name, 0), total.get(name, 0)) for name in dict.fromkeys([*total, *today])),
        ]

    @staticmethod
    def _period_stats(user_ids: list[UUID], since: date) -> dict[str, int | Decimal]:
        transactions = DailyReportService._transactions(user_ids).filter(created_at__date__gte=since)
        traders = {
            user_id
            for row in transactions.values_list("seller_id", "buyer_id", "seller_member_id", "buyer_member_id")
            for user_id in row
        }

        stats: dict[str, int | Decimal] = {
            "New accounts": User.objects.filter(id__in=user_ids, date_joined__date__gte=since).count(),
            "Active traders": len(traders.intersection(user_ids)),
            "Transactions": transactions.count(),
        }
        for status in TransactionStatus:
            stats[f"Transactions {status.value.replace('_', ' ')}"] = transactions.filter(status=status).count()
        for traceability in TransactionTraceability:
            stats[f"Traceability {traceability.value}"] = transactions.filter(traceability=traceability).count()

        volumes = (
            transactions.filter(status=TransactionStatus.ACCEPTED)
            .values("commodity__name", "commodity__unit")
            .annotate(total_volume=Sum("volume"))
            .order_by("commodity__name")
        )
        for item in volumes:
            stats[f"Accepted volume, {item['commodity__name']} ({item['commodity__unit']})"] = item["total_volume"]
        return stats

    @staticmethod
    def _transactions(user_ids: list[UUID]) -> QuerySet[Transaction]:
        return Transaction.objects.filter(
            Q(seller_id__in=user_ids)
            | Q(buyer_id__in=user_ids)
            | Q(seller_member_id__in=user_ids)
            | Q(buyer_member_id__in=user_ids)
            | Q(created_by_id__in=user_ids),
        )

    @staticmethod
    def _build_xlsx(
        report: DailyReport,
        users: dict[str, User | None],
        summary: list[tuple[str, int | Decimal, int | Decimal]],
    ) -> bytes:
        summary_sheet = tablib.Dataset(*summary, headers=("Metric", "Today", "Total"), title="Summary")

        users_sheet = tablib.Dataset(
            headers=("Identifier", "Status", "User ID", "Username", "Name", "Date Joined", "Transactions"),
            title="Users",
        )
        for identifier, user in users.items():
            if user is None:
                users_sheet.append((identifier, "Not registered", "", "", "", "", ""))
                continue
            transactions_count = (
                DailyReportService._transactions([user.id]).filter(created_at__date__gte=report.start_date).count()
            )
            users_sheet.append(
                (
                    identifier,
                    "Registered",
                    str(user.id),
                    user.username,
                    user.get_full_name(),
                    user.date_joined.strftime("%Y-%m-%d %H:%M"),
                    transactions_count,
                ),
            )

        user_ids = [user.id for user in users.values() if user]
        transactions = (
            DailyReportService._transactions(user_ids)
            .filter(created_at__date__gte=report.start_date)
            .select_related("commodity__group", "seller", "buyer")
            .order_by("created_at")
        )
        transactions_sheet = TransactionAdminResource().export(transactions)
        transactions_sheet.title = "Transactions"

        balances_sheet = tablib.Dataset(
            headers=("User ID", "Username", "Commodity", "Unit", "Volume"), title="Balances"
        )
        balances = Balance.objects.filter(user_id__in=user_ids).select_related("user", "commodity")
        for balance in balances.order_by("user__username", "commodity__name"):
            balances_sheet.append(
                (
                    str(balance.user_id),
                    balance.user.username,
                    balance.commodity.name,
                    balance.commodity.unit,
                    balance.volume,
                ),
            )

        return tablib.Databook((summary_sheet, users_sheet, transactions_sheet, balances_sheet)).export("xlsx")

    @staticmethod
    def _build_pdf(
        report: DailyReport,
        day: date,
        summary: list[tuple[str, int | Decimal, int | Decimal]],
    ) -> bytes:
        styles = getSampleStyleSheet()
        table = Table(
            [
                ("Metric", f"Today, {day:%d %b %Y}", f"Since {report.start_date:%d %b %Y}"),
                *((Paragraph(name, styles["Normal"]), today, total) for name, today, total in summary),
            ],
            colWidths=(260, 110, 110),
        )
        table.setStyle(
            TableStyle(
                (
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                    ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ),
            ),
        )

        output = BytesIO()
        document = SimpleDocTemplate(output, pagesize=A4, title=report.name)
        document.build(
            [
                Paragraph(report.name, styles["Title"]),
                Paragraph(f"{day:%d %b %Y}, times in UTC", styles["Normal"]),
                table,
            ],
        )
        return output.getvalue()

    @staticmethod
    def _lines(text: str) -> list[str]:
        return [line.strip() for line in text.splitlines() if line.strip()]

    @staticmethod
    def _normalize(identifier: str) -> str:
        try:
            return normalize_email(identifier.rstrip("."))
        except ValueError:
            phone = normalize_phone(identifier)
            return f"{SIERRA_LEONE_CODE}{phone[1:]}" if phone.startswith("0") else phone
