from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand
from django.db import transaction
from accounts.models import UserProfile
from accounts.module_permissions import sync_module_permissions, module_permissions


class Command(BaseCommand):
    help = "Create initial roles without overwriting existing group permissions."

    @transaction.atomic
    def handle(self, *args, **options):
        sync_module_permissions()
        for name in ("Citizen", "Rescuer", "Verifier", "Emergency Coordinator", "Administrator"):
            group, created = Group.objects.get_or_create(name=name)
            if name == "Administrator" and created:
                group.permissions.set(module_permissions())
            self.stdout.write(f"{name}: {'created' if created else 'preserved'}")
        citizen = Group.objects.get(name="Citizen")
        for user in get_user_model().objects.iterator():
            UserProfile.objects.get_or_create(user=user)
            if not user.groups.exists() and not user.is_superuser and not user.is_staff:
                user.groups.add(citizen)
