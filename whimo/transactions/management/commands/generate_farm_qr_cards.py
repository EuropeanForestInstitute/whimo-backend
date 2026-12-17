import csv
from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from whimo.transactions.qr_cards import (
    CardVerificationError,
    SpreadsheetError,
    build_cards,
    parse_bounding_box,
    read_rows,
    render_cards_pdf,
)


class Command(BaseCommand):
    help = "Generate printable farm QR cards from a cooperative spreadsheet"

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("input", type=Path, help="Spreadsheet with the farmer ids and their coordinates")
        parser.add_argument("output", type=Path, help="PDF file to write the cards to")
        parser.add_argument("--rejects", type=Path, help="CSV file to write the rejected rows to")
        parser.add_argument("--sheet", help="Sheet to read, the first one by default")
        parser.add_argument("--id-column", default="farmer id")
        parser.add_argument("--latitude-column", default="latitude")
        parser.add_argument("--longitude-column", default="longitude")
        parser.add_argument("--bounding-box", help="min_longitude,min_latitude,max_longitude,max_latitude")
        parser.add_argument("--columns", type=int, default=3)
        parser.add_argument("--rows", type=int, default=4)
        parser.add_argument("--error-level", default="M", choices=["L", "M", "Q", "H"])

    def handle(self, *_: Any, **options: Any) -> None:
        if not options["input"].exists():
            raise CommandError(f"{options['input']} does not exist")

        try:
            rows = read_rows(
                options["input"],
                sheet_name=options["sheet"],
                id_column=options["id_column"],
                latitude_column=options["latitude_column"],
                longitude_column=options["longitude_column"],
            )
            bounding_box = parse_bounding_box(options["bounding_box"])
        except SpreadsheetError as err:
            raise CommandError(f"{options['input']}: {err}") from err

        cards, rejected = build_cards(rows, bounding_box=bounding_box)

        try:
            pages = (
                render_cards_pdf(
                    cards,
                    options["output"],
                    columns=options["columns"],
                    rows=options["rows"],
                    error_level=options["error_level"],
                )
                if cards
                else 0
            )
        except CardVerificationError as err:
            raise CommandError(str(err)) from err

        if rejects_path := options["rejects"]:
            with rejects_path.open("w", newline="") as rejects_file:
                writer = csv.writer(rejects_file)
                writer.writerow(["Row", "Farmer ID", "Reason"])
                writer.writerows([(item.number, item.farmer_id, item.reason) for item in rejected])

        self.stdout.write(f"{len(rows)} rows: {len(cards)} cards on {pages} pages, {len(rejected)} rows rejected")
        if rejected and not options["rejects"]:
            for item in rejected:
                self.stdout.write(f"row {item.number}: {item.farmer_id or '-'}: {item.reason}")
