from django.conf import settings
from django.db import models


class Profile(models.Model):
    """An account's own choices. There is no row until the learner changes one."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='profile')
    in_ranking = models.BooleanField(default=True)

    def __str__(self):
        return f'Profile of {self.user}'
