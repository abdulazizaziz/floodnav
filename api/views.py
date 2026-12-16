import re
from django.urls import URLResolver, reverse
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView


class ApiRootView(APIView):
    """All registered APIs, including POST-only actions and parameterized details.

    This is a public directory of URLs. Each linked endpoint still enforces
    its existing authentication, module permissions and throttles.
    """
    permission_classes = [AllowAny]
    throttle_classes = []
    schema = None
    prefix = ''

    def get(self, request, format=None):
        from .urls import urlpatterns

        def patterns(items):
            for pattern in items:
                if isinstance(pattern, URLResolver):
                    yield from patterns(pattern.url_patterns)
                else:
                    yield pattern

        endpoints = {}
        base = reverse('api-root')
        for pattern in patterns(urlpatterns):
            if not pattern.name or pattern.name in endpoints or 'format' in pattern.pattern.regex.groupindex:
                continue
            callback = pattern.callback
            view_class = getattr(callback, 'cls', None)
            if view_class is None or issubclass(view_class, ApiRootView):
                continue
            route = str(pattern.pattern).removeprefix('^').removesuffix('$')
            route = re.sub(r'\(\?P<([^>]+)>[^)]+\)', r'{\1}', route).replace('/?', '/')
            if self.prefix and not route.startswith(self.prefix):
                continue
            actions = getattr(callback, 'actions', None)
            allowed = view_class.http_method_names
            if actions is not None:
                methods = {method.upper() for method in actions if method in allowed}
            else:
                methods = {method.upper() for method in allowed if hasattr(view_class, method)}
            if not methods:
                continue
            if 'GET' in methods and 'head' in allowed:
                methods.add('HEAD')
            if 'options' in allowed:
                methods.add('OPTIONS')
            url = request.build_absolute_uri(base + route).replace('%7B', '{').replace('%7D', '}')
            endpoints[pattern.name] = {'url': url, 'methods': sorted(methods)}

        return Response({
            'detail': 'FloodNav API directory. Replace {pk} with a record ID. Endpoint permissions still apply.',
            'endpoints': endpoints,
        })
