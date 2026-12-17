from http import HTTPStatus
from io import BytesIO
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook
from pytest_mock import MockerFixture

from tests.factories.users import UserFactory
from tests.helpers.clients import AdminClient
from tests.helpers.constants import ADMIN_PASSWORD

pytestmark = [pytest.mark.django_db]

FARM = ["F-001", "-6.204000", "35.102000"]


def spreadsheet(
    *farms: list[str], header: tuple[str, ...] = ("Farmer ID", "Latitude", "Longitude")
) -> SimpleUploadedFile:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(list(header))
    for farm in farms:
        sheet.append(farm)
    buffer = BytesIO()
    workbook.save(buffer)
    return SimpleUploadedFile("farms.xlsx", buffer.getvalue())


def form_data(**overrides: object) -> dict[str, object]:
    return {
        "spreadsheet": spreadsheet(FARM),
        "sheet": "",
        "id_column": "farmer id",
        "latitude_column": "latitude",
        "longitude_column": "longitude",
        "bounding_box": "",
        **overrides,
    }


@pytest.fixture
def mock_generate(mocker: MockerFixture) -> MagicMock:
    mock = mocker.patch("whimo.contrib.admin.qr_cards.generate_farm_qr_cards.delay")
    mock.return_value.id = str(uuid4())
    return mock


@pytest.fixture
def mock_async_result(mocker: MockerFixture) -> MagicMock:
    return mocker.patch("whimo.contrib.admin.qr_cards.AsyncResult", autospec=True)


@pytest.fixture
def mock_default_storage(mocker: MockerFixture) -> MagicMock:
    return mocker.patch("whimo.contrib.admin.qr_cards.default_storage")


class TestFarmQrCardsAdmin:
    FORM_URL = "admin:db_transaction_farm_qr_cards"
    RESULT_URL = "admin:db_transaction_farm_qr_cards_result"
    DOWNLOAD_URL = "admin:db_transaction_farm_qr_cards_download"

    def test_form(self, admin_client: AdminClient) -> None:
        # Arrange
        admin_client.login(UserFactory.create(superuser=True))

        # Act
        response = admin_client.get(reverse(self.FORM_URL))

        # Assert
        assert response.status_code == HTTPStatus.OK
        assert "Generate cards" in response.content.decode()

    def test_staff_without_permission_is_refused(self, admin_client: AdminClient) -> None:
        # Arrange
        admin_client.login(UserFactory.create(is_staff=True, password=ADMIN_PASSWORD))

        # Act
        response = admin_client.get(reverse(self.FORM_URL))

        # Assert
        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_upload_enqueues_cards_and_rejects(self, admin_client: AdminClient, mock_generate: MagicMock) -> None:
        # Arrange
        admin_client.login(UserFactory.create(superuser=True))
        data = form_data(
            spreadsheet=spreadsheet(
                ["F-001", "8.3", "-11.06"],
                ["F-002", "8.1", "-11.12"],
                [" ", "", "", "formatted row"],
                ["F-003", "8.3", "-11.06"],
                ["F-004", "NaN", "-11.06"],
                ["F-005", "91", "-11.06"],
                header=("Farmer ID", "Latitude", "Longitude", "Notes"),
            ),
        )

        # Act
        response = admin_client.post(reverse(self.FORM_URL), data=data)

        # Assert
        task_id = mock_generate.return_value.id
        assert response.status_code == HTTPStatus.FOUND
        assert response["Location"] == reverse(self.RESULT_URL, kwargs={"task_id": task_id})
        mock_generate.assert_called_once()
        cards, rejected = mock_generate.call_args.args
        assert [card["farmer_id"] for card in cards] == ["F-001", "F-002"]
        assert rejected == [
            {"number": 5, "farmer_id": "F-003", "reason": "same coordinates as F-001"},
            {"number": 6, "farmer_id": "F-004", "reason": "coordinates are not numbers"},
            {"number": 7, "farmer_id": "F-005", "reason": "coordinates are outside the bounding box"},
        ]

    def test_custom_columns_and_bounding_box_are_applied(
        self,
        admin_client: AdminClient,
        mock_generate: MagicMock,
    ) -> None:
        # Arrange
        admin_client.login(UserFactory.create(superuser=True))
        data = form_data(
            spreadsheet=spreadsheet(["P-1", "48.85", "2.35"], header=("Plot", "Lat", "Lng")),
            id_column="plot",
            latitude_column="lat",
            longitude_column="lng",
            bounding_box="2.0,48.0,3.0,49.0",
        )

        # Act
        admin_client.post(reverse(self.FORM_URL), data=data)

        # Assert
        cards, rejected = mock_generate.call_args.args
        assert [card["farmer_id"] for card in cards] == ["P-1"]
        assert not rejected

    @pytest.mark.parametrize(
        ("overrides", "error"),
        [
            ({"id_column": "plot id"}, "column &#x27;plot id&#x27; is missing"),
            ({"sheet": "Plots"}, "sheet &#x27;Plots&#x27; is missing"),
            ({"spreadsheet": SimpleUploadedFile("farms.xlsx", b"not a workbook")}, "not a readable spreadsheet"),
            ({"bounding_box": "2.0,48.0"}, "bounding box must be"),
            ({"bounding_box": "NaN,48.0,3.0,49.0"}, "bounding box must have ordered"),
            ({"bounding_box": "3.0,48.0,2.0,49.0"}, "bounding box must have ordered"),
        ],
    )
    def test_a_broken_upload_is_shown_on_the_form(
        self,
        admin_client: AdminClient,
        mock_generate: MagicMock,
        overrides: dict[str, object],
        error: str,
    ) -> None:
        # Arrange
        admin_client.login(UserFactory.create(superuser=True))

        # Act
        response = admin_client.post(reverse(self.FORM_URL), data=form_data(**overrides))

        # Assert
        assert response.status_code == HTTPStatus.OK
        assert error in response.content.decode()
        mock_generate.assert_not_called()

    def test_result_refreshes_until_the_cards_are_ready(
        self,
        admin_client: AdminClient,
        mock_async_result: MagicMock,
    ) -> None:
        # Arrange
        admin_client.login(UserFactory.create(superuser=True))
        mock_async_result.return_value.ready.return_value = False
        mock_async_result.return_value.successful.return_value = False

        # Act
        response = admin_client.get(reverse(self.RESULT_URL, kwargs={"task_id": uuid4()}))

        # Assert
        assert response.status_code == HTTPStatus.OK
        assert 'http-equiv="refresh"' in response.content.decode()

    def test_result_lists_the_rejects_and_links_the_pdf(
        self,
        admin_client: AdminClient,
        mock_async_result: MagicMock,
    ) -> None:
        # Arrange
        task_id = uuid4()
        admin_client.login(UserFactory.create(superuser=True))
        mock_async_result.return_value.id = str(task_id)
        mock_async_result.return_value.failed.return_value = False
        mock_async_result.return_value.result = {
            "path": f"qr_cards/{task_id}.pdf",
            "pages": 1,
            "cards": 1,
            "rejected": [{"number": 3, "farmer_id": "F-002", "reason": "duplicate farmer id"}],
        }

        # Act
        response = admin_client.get(reverse(self.RESULT_URL, kwargs={"task_id": task_id}))
        content = response.content.decode()

        # Assert
        assert response.status_code == HTTPStatus.OK
        assert "http-equiv" not in content
        assert "1 card on 1 page" in content
        assert "duplicate farmer id" in content
        assert reverse(self.DOWNLOAD_URL, kwargs={"task_id": task_id}) in content

    def test_result_shows_a_failure(self, admin_client: AdminClient, mock_async_result: MagicMock) -> None:
        # Arrange
        admin_client.login(UserFactory.create(superuser=True))
        mock_async_result.return_value.successful.return_value = False
        mock_async_result.return_value.result = "the code for F-001 does not decode"

        # Act
        response = admin_client.get(reverse(self.RESULT_URL, kwargs={"task_id": uuid4()}))

        # Assert
        assert "the code for F-001 does not decode" in response.content.decode()

    def test_download(
        self,
        admin_client: AdminClient,
        mock_async_result: MagicMock,
        mock_default_storage: MagicMock,
    ) -> None:
        # Arrange
        admin_client.login(UserFactory.create(superuser=True))
        mock_async_result.return_value.result = {"path": "qr_cards/cards.pdf"}
        mock_default_storage.open.return_value = BytesIO(b"%PDF-1.4")

        # Act
        response = admin_client.get(reverse(self.DOWNLOAD_URL, kwargs={"task_id": uuid4()}))

        # Assert
        assert response.status_code == HTTPStatus.OK
        assert response["Content-Disposition"] == 'attachment; filename="farm_qr_cards.pdf"'
        assert response.getvalue() == b"%PDF-1.4"
        mock_default_storage.open.assert_called_once_with("qr_cards/cards.pdf")

    def test_download_without_a_pdf_is_not_found(
        self,
        admin_client: AdminClient,
        mock_async_result: MagicMock,
    ) -> None:
        # Arrange
        admin_client.login(UserFactory.create(superuser=True))
        mock_async_result.return_value.result = {"path": None}

        # Act
        response = admin_client.get(reverse(self.DOWNLOAD_URL, kwargs={"task_id": uuid4()}))

        # Assert
        assert response.status_code == HTTPStatus.NOT_FOUND
