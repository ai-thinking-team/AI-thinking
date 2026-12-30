from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .learners import account_key, adopt_browser_work, forget_learner


@receiver(user_logged_in)
def keep_work_done_before_login(sender, request, user, **kwargs):
    # Logging in gives the browser a new session key; the cookie still names the old one.
    if request is not None:
        adopt_browser_work(request.COOKIES.get(settings.SESSION_COOKIE_NAME, ''), user)


@receiver(post_delete, sender=get_user_model())
def delete_work_with_account(sender, instance, **kwargs):
    # The records point to the account by text, so the database does not cascade.
    forget_learner(account_key(instance.pk))
