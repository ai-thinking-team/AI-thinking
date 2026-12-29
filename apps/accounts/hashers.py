from django.contrib.auth.hashers import Argon2PasswordHasher


class SmallServerArgon2Hasher(Argon2PasswordHasher):
    """Argon2id with the smallest settings OWASP recommends (19 MiB, 2 passes, 1 thread).

    Django's defaults need about eight times the processor time. On a free host
    with a tenth of a processor that is seconds per login, with every other
    learner waiting too.
    """

    memory_cost = 19 * 1024
    time_cost = 2
    parallelism = 1
