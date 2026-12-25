from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView, PasswordChangeView, RedirectURLMixin
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST
from django.views.generic import CreateView

from apps.learning_core.models import LearnerAttempt

from .forms import DeleteAccountForm, LoginForm, NewPasswordForm, SignUpForm
from .learners import account_key, has_work, learner_key
from .models import Profile


def _entry_context(request):
    return {
        'has_browser_work': has_work(learner_key(request)),
        'data_is_temporary': settings.DATA_IS_TEMPORARY,
    }


class LogInView(LoginView):
    template_name = 'accounts/login.html'
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        return super().get_context_data(**kwargs) | _entry_context(self.request)


@method_decorator([sensitive_post_parameters(), never_cache], name='dispatch')
class SignUpView(RedirectURLMixin, CreateView):
    template_name = 'accounts/signup.html'
    form_class = SignUpForm
    next_page = settings.LOGIN_REDIRECT_URL

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect(self.get_success_url())
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        login(self.request, form.save())
        return HttpResponseRedirect(self.get_success_url())

    def get_context_data(self, **kwargs):
        return super().get_context_data(**kwargs) | _entry_context(self.request) | {
            self.redirect_field_name: self.get_redirect_url(),
        }


@login_required
@never_cache
@sensitive_post_parameters()
@require_http_methods(['GET', 'POST'])
def account(request):
    """What the account holds, and the way to delete it."""
    form = DeleteAccountForm(request.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = request.user
        logout(request)
        user.delete()
        messages.success(request, _('Your account and everything in it have been deleted.'))
        return redirect('accounts:login')
    key = account_key(request.user.pk)
    attempts = LearnerAttempt.objects.filter(learning_session__browser_session_key=key)
    return render(request, 'accounts/account.html', {
        'form': form,
        'exercise_count': attempts.values('activity').distinct().count(),
        'attempt_count': attempts.count(),
        'in_ranking': not Profile.objects.filter(user=request.user, in_ranking=False).exists(),
        'data_is_temporary': settings.DATA_IS_TEMPORARY,
    })


@login_required
@require_POST
def ranking_choice(request):
    Profile.objects.update_or_create(
        user=request.user, defaults={'in_ranking': request.POST.get('show') == '1'},
    )
    return redirect('accounts:account')


@method_decorator(never_cache, name='dispatch')
class PasswordView(LoginRequiredMixin, PasswordChangeView):
    template_name = 'accounts/password.html'
    form_class = NewPasswordForm
    success_url = reverse_lazy('accounts:account')

    def form_valid(self, form):
        messages.success(self.request, _('Your password has been changed.'))
        return super().form_valid(form)
