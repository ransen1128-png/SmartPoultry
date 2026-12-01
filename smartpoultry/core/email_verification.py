"""Confirm possession of the email used to register a new account."""
from datetime import timedelta
from smtplib import SMTPException
from uuid import uuid4

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from accounts.models import PendingRegistration
from .email_backend import EmailDeliveryError
from .models import AccountRecovery


SALT = 'smartpoultry.registration-email'
EMAIL_CHANGE_SALT = 'smartpoultry.change-email'
LINK_LIFETIME = 48 * 60 * 60


def _send_confirmation(request, address, route, token, subject, instructions):
    path = reverse(route, args=[token])
    base_url = settings.PASSWORD_RESET_BASE_URL
    url = f'{base_url}{path}' if base_url else request.build_absolute_uri(path)
    return send_mail(
        subject, f'{instructions}\n\n{url}', settings.DEFAULT_FROM_EMAIL, [address],
    )


def send_verification(request, registration):
    if isinstance(registration, PendingRegistration):
        payload = {'pending': str(registration.pk)}
    else:
        payload = {'id': registration.pk, 'email': registration.email}
    token = signing.dumps(payload, salt=SALT)
    return _send_confirmation(
        request, registration.email, 'verify_registration', token, 'Verify your SmartPoultry email',
        'Complete your SmartPoultry registration within 48 hours by opening this link:',
    )


EMAIL_DELIVERY_ERRORS = (EmailDeliveryError, ImproperlyConfigured, SMTPException, OSError)


def start_registration(request, username, email, password, recovery_form):
    now = timezone.now()
    cooldown = 'registration-start:' + salted_hmac(SALT, email).hexdigest()
    if not cache.add(cooldown, True, timeout=60):
        raise ValidationError('A verification email was requested recently. Wait a minute before trying again.')
    try:
        PendingRegistration.objects.filter(expires_at__lte=now).delete()
        with transaction.atomic():
            registration = PendingRegistration.objects.create(
                username=username, email=email, password_hash=make_password(password),
                expires_at=now + timedelta(days=7), **recovery_form.hashed_details(),
            )
            if not send_verification(request, registration):
                raise EmailDeliveryError('Verification email was not sent.')
    except Exception:
        cache.delete(cooldown)
        raise


def _complete_registration(registrations):
    with transaction.atomic():
        registration = registrations.select_for_update().first()
        if registration is None:
            return False
        account = get_user_model().objects.create(
            username=registration.username, email=registration.email, password=registration.password_hash,
            email_verified_at=timezone.now(),
        )
        AccountRecovery.objects.create(
            user=account, question_one=registration.question_one, question_two=registration.question_two,
            answer_one_hash=registration.answer_one_hash, answer_two_hash=registration.answer_two_hash,
        )
        registration.delete()
    return True


def request_email_change(request, account, address):
    account.pending_email = address
    account.email_change_nonce = uuid4()
    account.save(update_fields=['pending_email', 'email_change_nonce'])
    token = signing.dumps({'id': account.pk, 'nonce': str(account.email_change_nonce)}, salt=EMAIL_CHANGE_SALT)
    if not _send_confirmation(
        request, address, 'verify_email_change', token, 'Confirm your new SmartPoultry email',
        'Confirm your new email address within 48 hours by opening this link:',
    ):
        raise EmailDeliveryError('The confirmation email could not be sent.')


@never_cache
@require_http_methods(['GET', 'POST'])
def verify_email_change(request, token):
    error = ''
    try:
        payload = signing.loads(token, salt=EMAIL_CHANGE_SALT, max_age=LINK_LIFETIME)
    except signing.SignatureExpired:
        error = 'This verification link has expired. Request a new link from your profile.'
    except signing.BadSignature:
        error = 'This verification link is invalid.'
    else:
        accounts = get_user_model().objects.filter(
            pk=payload['id'], email_change_nonce=payload['nonce'], is_active=True, is_active_user=True,
        ).exclude(pending_email='')
        if request.method == 'POST':
            try:
                with transaction.atomic():
                    account = accounts.select_for_update().first()
                    if account:
                        account.email = account.pending_email
                        account.email_verified_at = timezone.now()
                        account.pending_email = ''
                        account.email_change_nonce = None
                        account.save(update_fields=['email', 'email_verified_at', 'pending_email', 'email_change_nonce'])
            except IntegrityError:
                error = 'That email is already registered. Choose another email address in your profile.'
            else:
                if account:
                    messages.success(request, 'Your new email has been verified and saved.')
                    return redirect('profile' if request.user.pk == account.pk else 'login')
        if not error and not accounts.exists():
            error = 'This verification link has already been used or replaced.'
    return render(request, 'registration_email_verify.html', {
        'valid': not error, 'verification_error': error, 'email_change': True,
    }, status=400 if error else 200)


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
        if 'pending' in payload:
            return _verify_pending_registration(request, payload['pending'])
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


def _verify_pending_registration(request, registration_id):
    pending = PendingRegistration.objects.filter(pk=registration_id, expires_at__gt=timezone.now())
    error = ''
    if request.method == 'POST':
        try:
            if _complete_registration(pending):
                messages.success(request, 'Email verified. Your account has been created. You can now log in.',
                                 extra_tags='account-created')
                return redirect('login')
        except IntegrityError:
            error = 'That username or email is already registered. Start a new registration with different details.'
    if not error and not pending.exists():
        error = 'This verification link has already been used or the registration has expired.'
    return render(request, 'registration_email_verify.html', {
        'valid': not error, 'verification_error': error, 'pending_registration': True,
    }, status=400 if error else 200)


class ResendVerificationForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={'class': 'form-control', 'autocomplete': 'email'}))


@never_cache
@require_http_methods(['GET', 'POST'])
def resend_registration(request):
    form = ResendVerificationForm(request.POST if request.method == 'POST' else None)
    if form.is_valid():
        email = form.cleaned_data['email'].lower()
        registration = get_user_model().objects.filter(
            email__iexact=email, email_verification_pending=True, is_active_user=True,
        ).first()
        if registration is None:
            registration = PendingRegistration.objects.filter(
                email=email, expires_at__gt=timezone.now(),
            ).order_by('-expires_at').first()
        cache_key = 'registration-resend:' + salted_hmac(SALT, email).hexdigest()
        if registration and cache.add(cache_key, True, timeout=300):
            try:
                if not send_verification(request, registration):
                    cache.delete(cache_key)
            except EMAIL_DELIVERY_ERRORS:
                cache.delete(cache_key)
        messages.success(request, 'If a registration is awaiting verification, check your email for the verification link.')
        return redirect('login')
    return render(request, 'registration_email_verify.html', {'resend_form': form})
