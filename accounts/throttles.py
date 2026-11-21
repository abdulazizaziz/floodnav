from rest_framework.throttling import SimpleRateThrottle
from rest_framework.settings import api_settings


class AuthenticationThrottle(SimpleRateThrottle):
    scope = "authentication"

    def get_rate(self):
        return api_settings.DEFAULT_THROTTLE_RATES[self.scope]

    def get_cache_key(self, request, view):
        action = getattr(view, "action", "")
        if action not in ("create", "reset_password", "reset_password_confirm", "resend_activation", "activation") and view.__class__.__name__ not in ("TokenObtainPairView", "TokenRefreshView", "TokenVerifyView"):
            return None
        scope = "password_reset" if getattr(view, "action", "") in ("reset_password", "reset_password_confirm", "resend_activation") else "authentication"
        self.scope = scope
        self.rate = self.get_rate()
        self.num_requests, self.duration = self.parse_rate(self.rate)
        return self.cache_format % {"scope": scope, "ident": self.get_ident(request)}
