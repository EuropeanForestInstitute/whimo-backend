from unittest.mock import MagicMock

import pytest
from pytest_mock import MockerFixture

from whimo.contrib.tasks.qr_cards import generate_farm_qr_cards

pytestmark = [pytest.mark.django_db]

CARD = {
    "farmer_id": "F-001",
    "payload": (
        '{"type":"Feature","properties":{"farmer_id":"F-001"},'
        '"geometry":{"type":"Point","coordinates":[35.102,-6.204]}}'
    ),
}
REJECTED = {"number": 3, "farmer_id": "F-002", "reason": "duplicate farmer id"}


@pytest.fixture
def mock_default_storage(mocker: MockerFixture) -> MagicMock:
    mock = mocker.patch("whimo.contrib.tasks.qr_cards.default_storage")
    mock.save.side_effect = lambda name, _: name
    return mock


class TestGenerateFarmQrCards:
    def test_the_pdf_is_stored_under_the_task_id(self, mock_default_storage: MagicMock) -> None:
        # Act
        result = generate_farm_qr_cards.apply(args=([CARD], [REJECTED]), task_id="task-1").get()

        # Assert
        assert result == {"path": "qr_cards/task-1.pdf", "pages": 1, "cards": 1, "rejected": [REJECTED]}
        content = mock_default_storage.save.call_args.args[1]
        assert content.read().startswith(b"%PDF")

    def test_without_cards_nothing_is_stored(self, mock_default_storage: MagicMock) -> None:
        # Act
        result = generate_farm_qr_cards.apply(args=([], [REJECTED]), task_id="task-1").get()

        # Assert
        assert result == {"path": None, "pages": 0, "cards": 0, "rejected": [REJECTED]}
        mock_default_storage.save.assert_not_called()
