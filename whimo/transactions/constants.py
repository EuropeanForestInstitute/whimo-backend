from datetime import timedelta

LOCATION_S3_PREFIX = "locations"
QR_CARDS_S3_PREFIX = "qr_cards"
CHAIN_TIER_FIELD = "_chain_tier"
CLIENT_CLOCK_SKEW = timedelta(minutes=5)
LOCATION_FILE_SIGNATURES = (
    (b"\xd0\xcf\x11\xe0", ".xls"),
    (b"%PDF", ".pdf"),
    (b"\x89PNG", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"{", ".geojson"),
    (b"<?xml", ".kml"),
    (b"<kml", ".kml"),
)
