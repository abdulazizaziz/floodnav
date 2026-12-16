from django.contrib.admin.apps import AdminConfig


class AccountAdminConfig(AdminConfig):
    default_site = "accounts.sites.AccountAdminSite"
