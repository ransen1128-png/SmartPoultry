"""Confirm possession of the email used to register a new account."""
from smtplib import SMTPException

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import send_mail
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .email_backend import EmailDeliveryError


SALT = 'smartpoultry.registration-email'
LINK_LIFETIME = 48 * 60 * 60


def send_verification(request, account):
    token = signing.dumps({'id': account.pk, 'email': account.email}, salt=SALT)
    path = reverse('verify_registration', args=[token])
    base_url = settings.PASSWORD_RESET_BASE_URL
    url = f'{base_url}{path}' if base_url else request.build_absolute_uri(path)
    return send_mail(
        'Verify your SmartPoultry email',
        f'Confirm your SmartPoultry account within 48 hours by opening this link:\n\n{url}',
        settings.DEFAULT_FROM_EMAIL, [account.email],
    )


@never_cache
@require_http_methods(['GET', 'POST'])
def verify_registration(request, token):
    error = ''
    try:
        payload = signing.loads(token, salt=SALT, max_age=LINK_LIFETIME)
    except signing.SignatureExpired:
        error = 'This verification link has expired. Request a new link.'
    except signing.BadSignature:
        error = 'This verification link is invalid.'
    else:
        account = get_user_model().objects.filter(pk=payload['id'], email=payload['email'])
        pending = account.filter(email_verification_pending=True, is_active_user=True)
        if request.method == 'POST' and pending.update(
            email_verification_pending=False, email_verified_at=timezone.now(), is_active=True,
        ):
            messages.success(request, 'Email verified. You can now log in.')
            return redirect('login')
        if not pending.exists():
            error = ('This verification link has already been used.' if
                     account.filter(email_verified_at__isnull=False).exists()
                     else 'This verification link is no longer available.')
    return render(request, 'registration_email_verify.html', {
        'valid': not error, 'verification_error': error,
    }, status=400 if error else 200)


class ResendVerificationForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={'class': 'form-control', 'autocomplete': 'email'}))


@never_cache
@require_http_methods(['GET', 'POST'])
def resend_registration(request):
    form = ResendVerificationForm(request.POST if request.method == 'POST' else None)
    if form.is_valid():
        email = form.cleaned_data['email'].lower()
        account = get_user_model().objects.filter(
            email__iexact=email, email_verification_pending=True, is_active_user=True,
        ).first()
        cache_key = 'registration-resend:' + salted_hmac(SALT, email).hexdigest()
        if account and cache.add(cache_key, True, timeout=300):
            try:
                send_verification(request, account)
            except (EmailDeliveryError, ImproperlyConfigured, SMTPException, OSError):
                cache.delete(cache_key)
        messages.success(request, 'If this account is awaiting verification, check your email for the verification link.')
        return redirect('login')
    return render(request, 'registration_email_verify.html', {'resend_form': form})
