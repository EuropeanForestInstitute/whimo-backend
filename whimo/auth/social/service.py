from dataclasses import dataclass

from authlib.common.errors import AuthlibBaseError
from authlib.integrations.django_client import OAuth
from django.conf import settings
from django.db import transaction
from rest_framework_simplejwt.tokens import RefreshToken

from whimo.auth.jwt.mappers import AccessRefreshTokenMapper
from whimo.auth.jwt.schemas.dto import AccessRefreshTokenDTO
from whimo.auth.social.schemas.dto import OAuthProvider, OAuthUserInfo
from whimo.auth.social.schemas.errors import OAuthError
from whimo.auth.social.schemas.requests import OAuthCodeRequest, OAuthIdTokenRequest
from whimo.db.enums import GadgetType
from whimo.db.models import Gadget, User


@dataclass(slots=True)
class OAuthService:
    @staticmethod
    def authorize_id_token(request: OAuthIdTokenRequest, provider: OAuthProvider) -> AccessRefreshTokenDTO:
        try:
            data = OAuthService._parse_id_token(request, provider)
        except AuthlibBaseError as err:
            raise OAuthError(errors={err.error: err.description}) from err
        except Exception as err:
            raise OAuthError(errors={"oauth_error": str(err)}) from err
        user_info = OAuthUserInfo(**data)
        return OAuthService._process_user_info(user_info)

    @staticmethod
    def authorize_code(request: OAuthCodeRequest, provider: OAuthProvider) -> AccessRefreshTokenDTO:
        try:
            data = OAuthService._parse_code(request, provider)
        except AuthlibBaseError as err:
            raise OAuthError(errors={err.error: err.description}) from err
        except Exception as err:
            raise OAuthError(errors={"oauth_error": str(err)}) from err
        user_info = OAuthUserInfo(**data)
        return OAuthService._process_user_info(user_info)

    @staticmethod
    def _process_user_info(userinfo: OAuthUserInfo) -> AccessRefreshTokenDTO:
        try:
            user = OAuthService._fetch_user_with_gadget(userinfo)
        except Gadget.DoesNotExist:
            user = OAuthService._create_user_with_gadget(userinfo)

        refresh = RefreshToken.for_user(user)
        return AccessRefreshTokenMapper.to_dto(refresh)

    @staticmethod
    def _parse_id_token(request: OAuthIdTokenRequest, provider: OAuthProvider) -> dict:
        if provider == OAuthProvider.GOOGLE:
            return OAuthService._parse_google_id_token(request)
        if provider == OAuthProvider.APPLE:
            return OAuthService._parse_apple_id_token(request)
        raise NotImplementedError  # pragma: no cover

    @staticmethod
    def _parse_code(request: OAuthCodeRequest, provider: OAuthProvider) -> dict:
        if provider == OAuthProvider.GOOGLE:
            return OAuthService._parse_google_code(request)
        if provider == OAuthProvider.APPLE:
            return OAuthService._parse_apple_code(request)
        raise NotImplementedError  # pragma: no cover

    @staticmethod
    def _parse_google_id_token(request: OAuthIdTokenRequest) -> dict:
        oauth = OAuthService._get_google_oauth(with_client_claims=False)

        token = {"id_token": request.id_token}
        claims_options = {
            "iss": {"essential": True, "values": ["https://accounts.google.com", "accounts.google.com"]},
            "aud": OAuthService._audience_option(settings.OAUTH_GOOGLE_ID_TOKEN_AUDIENCES),
        }
        return oauth.google.parse_id_token(token=token, nonce=request.nonce, claims_options=claims_options)

    @staticmethod
    def _parse_apple_id_token(request: OAuthIdTokenRequest) -> dict:
        oauth = OAuthService._get_apple_oauth(with_client_claims=False)

        token = {"id_token": request.id_token}
        claims_options = {
            "iss": {"essential": True, "value": "https://appleid.apple.com"},
            "aud": OAuthService._audience_option(settings.OAUTH_APPLE_ID_TOKEN_AUDIENCES),
        }
        return oauth.apple.parse_id_token(token=token, nonce=request.nonce, claims_options=claims_options)

    @staticmethod
    def _audience_option(audiences: list[str]) -> dict:
        if not audiences:
            raise AuthlibBaseError(error="invalid_claim", description="No ID token audience is configured")
        return {"essential": True, "values": audiences}

    @staticmethod
    def _parse_google_code(request: OAuthCodeRequest) -> dict:
        oauth = OAuthService._get_google_oauth(with_client_claims=True)

        token = oauth.google.fetch_access_token(**request.model_dump())
        return oauth.google.parse_id_token(token=token, nonce=request.nonce)

    @staticmethod
    def _parse_apple_code(request: OAuthCodeRequest) -> dict:
        oauth = OAuthService._get_apple_oauth(with_client_claims=True)

        token = oauth.apple.fetch_access_token(**request.model_dump())
        claims_options = {"iss": {"value": "https://appleid.apple.com"}}
        return oauth.apple.parse_id_token(token=token, nonce=request.nonce, claims_options=claims_options)

    @staticmethod
    def _get_google_oauth(with_client_claims: bool) -> OAuth:
        oauth = OAuth()

        params = {}
        if with_client_claims:
            params = {
                "client_id": settings.OAUTH_GOOGLE_CLIENT_ID,
                "client_secret": settings.OAUTH_GOOGLE_CLIENT_SECRET,
            }

        oauth.register(
            name="google",
            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
            client_kwargs={"scope": "openid email"},
            **params,
        )
        return oauth

    @staticmethod
    def _get_apple_oauth(with_client_claims: bool) -> OAuth:
        oauth = OAuth()

        params = {}
        if with_client_claims:
            params = {
                "client_id": settings.OAUTH_APPLE_CLIENT_ID,
                "client_secret": settings.OAUTH_APPLE_CLIENT_SECRET,
            }

        oauth.register(
            name="apple",
            server_metadata_url="https://account.apple.com/.well-known/openid-configuration",
            client_kwargs={"scope": "openid email"},
            **params,
        )
        return oauth

    @staticmethod
    def _fetch_user_with_gadget(userinfo: OAuthUserInfo) -> User:  # type: ignore
        gadget = Gadget.objects.select_related("user").get(identifier=userinfo.email, type=GadgetType.EMAIL)
        if gadget.is_verified or not userinfo.email_verified:
            return gadget.user

        with transaction.atomic():
            if not gadget.user.gadgets.filter(is_verified=True).exists():
                gadget.user.set_unusable_password()
                gadget.user.save(update_fields=["password"])
            gadget.is_verified = True
            gadget.save(update_fields=["updated_at", "is_verified"])
        return gadget.user

    @staticmethod
    def _create_user_with_gadget(userinfo: OAuthUserInfo) -> User:  # type: ignore
        with transaction.atomic():
            user = User.objects.create_custom_user(password=None)
            Gadget.objects.create(
                user=user,
                type=GadgetType.EMAIL,
                identifier=userinfo.email,
                is_verified=userinfo.email_verified,
            )
        return user
