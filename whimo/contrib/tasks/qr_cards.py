from io import BytesIO
from typing import Any

from celery import Task, current_app
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

from whimo.transactions.constants import QR_CARDS_S3_PREFIX
from whimo.transactions.qr_cards import FarmCard, render_cards_pdf


@current_app.task(bind=True)
def generate_farm_qr_cards(self: Task, cards: list[dict[str, str]], rejected: list[dict[str, Any]]) -> dict[str, Any]:
    path, pages = None, 0
    if cards:
        buffer = BytesIO()
        pages = render_cards_pdf([FarmCard(**card) for card in cards], buffer)
        path = default_storage.save(f"{QR_CARDS_S3_PREFIX}/{self.request.id}.pdf", ContentFile(buffer.getvalue()))

    return {"path": path, "pages": pages, "cards": len(cards), "rejected": rejected}
