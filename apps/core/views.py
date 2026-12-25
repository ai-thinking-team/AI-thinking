from django.shortcuts import redirect


def home(request):
    """Coding is the whole site, so Home is its exercise list.

    Redirecting instead of drawing the list here keeps this address free of database
    queries: health checks ask for it all day, and a free database has to sleep.
    """
    return redirect('coding_quiz:home')
