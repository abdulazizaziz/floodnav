from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver
from .models import UserProfile


@receiver(post_save, sender=get_user_model())
def provision_user(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        administrative = instance.is_staff or instance.is_superuser
        UserProfile.objects.get_or_create(user=instance, defaults={"account_type":
            UserProfile.AccountType.ADMIN if administrative else UserProfile.AccountType.CITIZEN})
        if not administrative:
            group, _ = Group.objects.get_or_create(name="Citizen")
            instance.groups.add(group)


@receiver(pre_save, sender=get_user_model())
def revoke_on_security_change(sender, instance, raw=False, **kwargs):
    if raw or not instance.pk:
        return
    old = sender.objects.filter(pk=instance.pk).values("password", "is_active").first()
    if old and (old["password"] != instance.password or (old["is_active"] and not instance.is_active)):
        from .services import revoke_sessions
        revoke_sessions(instance)
