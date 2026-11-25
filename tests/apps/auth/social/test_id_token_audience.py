from unittest.mock import MagicMock

import pytest
from authlib.jose import JWTClaims
from pytest_django.fixtures import SettingsWrapper
from pytest_mock import MockerFixture

from whimo.auth.social.schemas.dto import OAuthProvider
from whimo.auth.social.schemas.errors import OAuthError
from whimo.auth.social.schemas.requests import OAuthIdTokenRequest
from whimo.auth.social.service import OAuthService


@pytest.mark.django_db
@pytest.mark.parametrize("provider", [OAuthProvider.GOOGLE, OAuthProvider.APPLE])
@pytest.mark.parametrize(
    ("audiences", "claims"),
    [(["trusted-client"], {"aud": "unrecognized-client"}), (["trusted-client"], {}), ([], {"aud": "trusted-client"})],
)
def test_mobile_login_rejects_untrusted_audience(
    provider: OAuthProvider,
    audiences: list[str],
    claims: dict[str, str],
    settings: SettingsWrapper,
    mocker: MockerFixture,
) -> None:
    setattr(settings, f"OAUTH_{provider.name}_ID_TOKEN_AUDIENCES", audiences)
    oauth = MagicMock()
    provider_client = getattr(oauth, provider.value)
    provider_client.parse_id_token.side_effect = lambda **kwargs: JWTClaims(
        claims, {}, options={"aud": kwargs.get("claims_options", {}).get("aud", {})}
    ).validate()
    mocker.patch("whimo.auth.social.service.OAuth", return_value=oauth)
    process_user = mocker.patch.object(OAuthService, "_process_user_info")

    with pytest.raises(OAuthError):
        OAuthService.authorize_id_token(OAuthIdTokenRequest(id_token="id-token"), provider)

    process_user.assert_not_called()
    assert provider_client.parse_id_token.call_count == bool(audiences)
