from dataclasses import asdict
from decimal import Decimal
from typing import Any
from uuid import UUID

from celery.result import AsyncResult
from django import forms
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView, TemplateView, View
from unfold.views import UnfoldModelAdminViewMixin
from unfold.widgets import UnfoldAdminFileFieldWidget, UnfoldAdminTextInputWidget

from whimo.contrib.tasks.qr_cards import generate_farm_qr_cards
from whimo.transactions.qr_cards import SpreadsheetError, build_cards, infer_bounding_box, parse_bounding_box, read_rows


def is_transactions_link_active(request: HttpRequest) -> bool:
    return request.path.startswith(reverse("admin:db_transaction_changelist")) and not request.path.startswith(
        reverse("admin:db_transaction_farm_qr_cards"),
    )


class FarmQrCardsForm(forms.Form):
    spreadsheet = forms.FileField(
        label=_("Spreadsheet"),
        help_text=_("An .xlsx file with one farm per row: the farmer id and the farm coordinates."),
        widget=UnfoldAdminFileFieldWidget(attrs={"accept": ".xlsx"}),
    )
    sheet = forms.CharField(
        label=_("Sheet"),
        required=False,
        help_text=_("Leave empty to read the first sheet."),
        widget=UnfoldAdminTextInputWidget(),
    )
    id_column = forms.CharField(label=_("Farmer ID column"), initial="farmer id", widget=UnfoldAdminTextInputWidget())
    latitude_column = forms.CharField(
        label=_("Latitude column"), initial="latitude", widget=UnfoldAdminTextInputWidget()
    )
    longitude_column = forms.CharField(
        label=_("Longitude column"),
        initial="longitude",
        widget=UnfoldAdminTextInputWidget(),
    )
    bounding_box = forms.CharField(
        label=_("Bounding box"),
        required=False,
        help_text=_(
            "Leave empty to calculate bounds from the spreadsheet. To restrict the area, enter four numbers "
            "in this order: min longitude, min latitude, max longitude, max latitude.",
        ),
        widget=UnfoldAdminTextInputWidget(),
    )

    def clean_bounding_box(self) -> tuple[Decimal, Decimal, Decimal, Decimal] | None:
        if not self.cleaned_data["bounding_box"]:
            return None
        try:
            return parse_bounding_box(self.cleaned_data["bounding_box"])
        except SpreadsheetError as err:
            raise forms.ValidationError(str(err)) from err

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean() or {}
        if self.errors:
            return cleaned_data

        try:
            cleaned_data["rows"] = read_rows(
                cleaned_data["spreadsheet"],
                sheet_name=cleaned_data["sheet"],
                id_column=cleaned_data["id_column"],
                latitude_column=cleaned_data["latitude_column"],
                longitude_column=cleaned_data["longitude_column"],
            )
        except SpreadsheetError as err:
            self.add_error("spreadsheet", str(err))

        return cleaned_data


class FarmQrCardsView(UnfoldModelAdminViewMixin, FormView):
    title = _("Farm QR Cards")
    permission_required = ("db.view_transaction",)
    template_name = "admin/qr_cards/form.html"
    form_class = FarmQrCardsForm

    def form_valid(self, form: FarmQrCardsForm) -> HttpResponse:
        rows = form.cleaned_data["rows"]
        bounding_box = form.cleaned_data["bounding_box"] or infer_bounding_box(rows)
        cards, rejected = build_cards(rows, bounding_box=bounding_box)
        task = generate_farm_qr_cards.delay([asdict(card) for card in cards], [asdict(item) for item in rejected])
        return redirect("admin:db_transaction_farm_qr_cards_result", task_id=task.id)


class FarmQrCardsResultView(UnfoldModelAdminViewMixin, TemplateView):
    title = _("Farm QR Cards")
    permission_required = ("db.view_transaction",)
    template_name = "admin/qr_cards/result.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        result = AsyncResult(str(kwargs["task_id"]))
        context = super().get_context_data(**kwargs, result=result)
        if result.successful():
            context["rejected_table"] = {
                "headers": [_("Row"), _("Farmer ID"), _("Reason")],
                "rows": [[item["number"], item["farmer_id"], item["reason"]] for item in result.result["rejected"]],
            }
        return context


class FarmQrCardsDownloadView(UnfoldModelAdminViewMixin, View):
    permission_required = ("db.view_transaction",)

    def get(self, _: HttpRequest, task_id: UUID) -> FileResponse:
        result = AsyncResult(str(task_id))
        if not result.successful() or not result.result["path"]:
            raise Http404

        return FileResponse(
            default_storage.open(result.result["path"]),
            as_attachment=True,
            filename="farm_qr_cards.pdf",
        )
