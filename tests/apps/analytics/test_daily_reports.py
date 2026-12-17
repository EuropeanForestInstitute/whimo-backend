from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import MagicMock

import pytest
from django.core.mail import EmailMessage
from django.utils import timezone
from openpyxl import load_workbook
from pytest_mock import MockerFixture

from tests.factories.commodities import CommodityFactory
from tests.factories.transactions import TransactionFactory
from tests.factories.users import GadgetFactory, UserFactory
from whimo.analytics.reports import DailyReportService
from whimo.contrib.tasks.reports import send_daily_reports
from whimo.db.enums import TransactionStatus, TransactionType
from whimo.db.models import DailyReport, Transaction, User

pytestmark = [pytest.mark.django_db]

PHONE = "23276000001"
EMAIL = "listed@example.com"


@pytest.fixture
def listed_user() -> User:
    user = UserFactory.create(with_gadgets=False)
    GadgetFactory.create(user=user, phone=True, identifier=PHONE, is_verified=True)
    return user


@pytest.fixture
def report() -> DailyReport:
    return DailyReport.objects.create(
        name="PMB pilot",
        recipients="edwin@example.com\n\nefi@example.com",
        identifiers=f"076 000001\n{EMAIL}.\n",
        start_date=timezone.now().date() - timedelta(days=30),
    )


class TestDailyReportService:
    def test_identifiers_are_matched_after_normalization(self, report: DailyReport, listed_user: User) -> None:
        # Arrange
        email_user = UserFactory.create(with_gadgets=False)
        GadgetFactory.create(user=email_user, email=True, identifier=EMAIL, is_verified=True)

        # Act
        users = DailyReportService.match_users(report)

        # Assert
        assert users == {"076 000001": listed_user, f"{EMAIL}.": email_user}

    def test_report_covers_listed_users_for_the_day_and_since_the_start(
        self,
        report: DailyReport,
        listed_user: User,
        mailoutbox: list[EmailMessage],
    ) -> None:
        # Arrange
        commodity = CommodityFactory.create()
        today = TransactionFactory.create(
            seller=listed_user,
            type=TransactionType.DOWNSTREAM,
            status=TransactionStatus.ACCEPTED,
            commodity=commodity,
            volume=Decimal("10.00"),
        )
        earlier = TransactionFactory.create(
            buyer=listed_user,
            type=TransactionType.DOWNSTREAM,
            status=TransactionStatus.PENDING,
            commodity=commodity,
        )
        Transaction.objects.filter(pk=earlier.pk).update(created_at=timezone.now() - timedelta(days=3))
        TransactionFactory.create(type=TransactionType.DOWNSTREAM, status=TransactionStatus.ACCEPTED)

        # Act
        DailyReportService.send(report)

        # Assert
        (message,) = mailoutbox
        assert message.to == ["edwin@example.com", "efi@example.com"]
        (xlsx_name, xlsx, _), (pdf_name, pdf, _) = message.attachments
        assert xlsx_name.endswith(".xlsx")
        assert pdf_name.endswith(".pdf")
        assert pdf.startswith(b"%PDF")

        workbook = load_workbook(BytesIO(xlsx))
        assert workbook.sheetnames == ["Summary", "Users", "Transactions", "Balances"]
        summary = {row[0]: row[1:] for row in workbook["Summary"].iter_rows(min_row=2, values_only=True)}
        assert summary["Users in the list"] == (2, 2)
        assert summary["Registered users"] == (1, 1)
        assert summary["New accounts"] == (1, 1)
        assert summary["Active traders"] == (1, 1)
        assert summary["Transactions"] == (1, 2)
        assert summary["Transactions accepted"] == (1, 1)
        assert summary["Transactions pending"] == (0, 1)
        assert summary[f"Accepted volume, {commodity.name} ({commodity.unit})"] == (10, 10)

        users = [row[:2] for row in workbook["Users"].iter_rows(min_row=2, values_only=True)]
        assert users == [("076 000001", "Registered"), (f"{EMAIL}.", "Not registered")]
        transactions = [row[0] for row in workbook["Transactions"].iter_rows(min_row=2, values_only=True)]
        assert transactions == [str(earlier.id), str(today.id)]


class TestSendDailyReports:
    def test_only_active_reports_are_sent(self, report: DailyReport, mocker: MockerFixture) -> None:
        # Arrange
        DailyReport.objects.create(
            name="Paused", recipients="a@example.com", start_date=report.start_date, is_active=False
        )
        mock_send: MagicMock = mocker.patch("whimo.contrib.tasks.reports.send_daily_report.delay")

        # Act
        send_daily_reports()

        # Assert
        mock_send.assert_called_once_with(str(report.id))
