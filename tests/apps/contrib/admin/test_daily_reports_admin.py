from datetime import date
from http import HTTPStatus

import pytest
from django.urls import reverse
from pytest_mock import MockerFixture

from tests.factories.users import UserFactory
from tests.helpers.clients import AdminClient
from whimo.db.models import DailyReport

pytestmark = [pytest.mark.django_db]


class TestDailyReportsAdmin:
    CHANGE_URL = "admin:db_dailyreport_change"
    SEND_NOW_URL = "admin:db_dailyreport_send_now"

    @pytest.fixture
    def report(self) -> DailyReport:
        return DailyReport.objects.create(
            name="PMB pilot",
            recipients="edwin@example.com",
            identifiers="unknown@example.com",
            start_date=date(2026, 12, 1),
        )

    def test_change_page_lists_unregistered_identifiers(self, admin_client: AdminClient, report: DailyReport) -> None:
        # Arrange
        admin_client.login(UserFactory.create(superuser=True))

        # Act
        response = admin_client.get(reverse(self.CHANGE_URL, args=(report.pk,)))

        # Assert
        assert response.status_code == HTTPStatus.OK
        assert "unknown@example.com" in response.content.decode()

    def test_send_now_queues_the_report(
        self,
        admin_client: AdminClient,
        report: DailyReport,
        mocker: MockerFixture,
    ) -> None:
        # Arrange
        admin_client.login(UserFactory.create(superuser=True))
        mock_send = mocker.patch("whimo.contrib.admin.reports.send_daily_report.delay")

        # Act
        response = admin_client.get(reverse(self.SEND_NOW_URL, args=(report.pk,)))

        # Assert
        assert response.status_code == HTTPStatus.FOUND
        mock_send.assert_called_once_with(str(report.pk))
