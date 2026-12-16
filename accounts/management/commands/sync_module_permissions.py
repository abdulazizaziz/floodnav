from django.core.management.base import BaseCommand
from accounts.module_permissions import sync_module_permissions


class Command(BaseCommand):
    help = "Idempotently create registered module permissions without changing any grants."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")

    def handle(self, *args, **options):
        sync_module_permissions(using=options["database"])
        self.stdout.write(self.style.SUCCESS("Module permissions synchronized; existing grants preserved."))
