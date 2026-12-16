from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "accounts"

    def ready(self):
        from . import signals  # noqa: F401
        from django.db.models.signals import post_migrate
        from .module_permissions import load_configured_modules, sync_module_permissions
        load_configured_modules()
        post_migrate.connect(sync_module_permissions, sender=self, dispatch_uid="accounts.module_permissions")
