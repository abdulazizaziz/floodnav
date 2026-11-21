from django.utils import timezone
from django.core.exceptions import ValidationError
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication
from .models import UserSession


class SessionJWTAuthentication(JWTAuthentication):
    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        sid = validated_token.get("sid")
        try:
            session = UserSession.objects.filter(pk=sid, user=user, revoked=False, expires_at__gt=timezone.now()).first() if sid else None
        except (ValueError, ValidationError):
            session = None
        if session is None:
            raise AuthenticationFailed("Session expired or revoked.")
        UserSession.objects.filter(pk=session.pk).update(last_activity=timezone.now())
        return user
