"""Account registration with session-bound, single-use email codes."""
from datetime import timedelta
from secrets import randbelow
from uuid import uuid4

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from accounts.models import RegistrationCode
from .email_backend import EmailDeliveryError
from .email_verification import EMAIL_DELIVERY_ERRORS
from .models import AccountRecovery
from .recovery_questions import RecoverySetupForm


SESSION_KEY = 'registration_code_nonce'
CODE_LIFETIME = timedelta(minutes=5)
GRANT_LIFETIME = timedelta(minutes=15)
RESEND_DELAY = timedelta(seconds=60)
SEND_WINDOW = timedelta(hours=1)
MAX_ATTEMPTS = 5
MAX_SENDS = 5


class AccountForm(forms.Form):
    email = forms.EmailField(max_length=254)
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    username = forms.CharField(max_length=150)
    password = forms.CharField(strip=False, widget=forms.PasswordInput)
    password2 = forms.CharField(strip=False, widget=forms.PasswordInput)

    def __init__(self, *args, verified_email=None, **kwargs):
        super().__init__(*args, **kwargs)
        if verified_email is not None:
            self.initial['email'] = verified_email
            self.fields['email'].disabled = True

    def clean_email(self):
        email = self.cleaned_data['email'].lower()
        if not email.endswith('@gmail.com'):
            raise ValidationError('Enter a valid Gmail address.')
        if get_user_model().objects.filter(email__iexact=email).exists():
            raise ValidationError('This email already has a SmartPoultry account.')
        return email

    def clean_username(self):
        users = get_user_model()
        username = users.normalize_username(self.cleaned_data['username'])
        users._meta.get_field('username').run_validators(username)
        if users.objects.filter(username=username).exists():
            raise ValidationError('Username already taken.')
        return username

    def clean(self):
        data = super().clean()
        password = data.get('password')
        if password:
            if data.get('password2') and password != data['password2']:
                self.add_error('password2', 'Passwords do not match.')
            account = get_user_model()(
                username=data.get('username', ''), email=data.get('email', ''),
                first_name=data.get('first_name', ''), last_name=data.get('last_name', ''),
            )
            try:
                validate_password(password, account)
            except ValidationError as error:
                self.add_error('password', error)
        return data


def _challenge(request):
    nonce = request.session.get(SESSION_KEY)
    return RegistrationCode.objects.filter(nonce=nonce) if nonce else RegistrationCode.objects.none()


def _hash(nonce, code):
    return salted_hmac('smartpoultry.registration-otp', f'{nonce}:{code}', algorithm='sha256').hexdigest()


def _resend_at(challenge):
    ready = challenge.sent_at + RESEND_DELAY
    if challenge.sends_in_window >= MAX_SENDS:
        ready = max(ready, challenge.time_window_started_at + SEND_WINDOW)
    if challenge.verified_at:
        ready = max(ready, challenge.verified_at + GRANT_LIFETIME)
    return ready


def _issue_code(request, email, *, prior_nonce=None, registration_details=None):
    now = timezone.now()
    if get_user_model().objects.filter(email__iexact=email).exists():
        raise ValidationError('This email already has a SmartPoultry account.')
    RegistrationCode.objects.filter(sent_at__lt=now - SEND_WINDOW).delete()
    with transaction.atomic():
        challenge, created = RegistrationCode.objects.select_for_update().get_or_create(
            email=email, defaults={'sent_at': now, 'time_window_started_at': now},
        )
        if prior_nonce and str(challenge.nonce) != prior_nonce:
            raise ValidationError('This verification session has changed. Start registration again.')
        if not created and now < _resend_at(challenge):
            raise ValidationError('Please wait before requesting another code.')
        if now >= challenge.time_window_started_at + SEND_WINDOW:
            challenge.time_window_started_at = now
            challenge.sends_in_window = 0
        code = f'{randbelow(1_000_000):06d}'
        while challenge.code_hash and constant_time_compare(challenge.code_hash, _hash(challenge.nonce, code)):
            code = f'{randbelow(1_000_000):06d}'
        challenge.nonce = uuid4()
        challenge.code_hash = _hash(challenge.nonce, code)
        challenge.sent_at = now
        challenge.attempts = 0
        challenge.verified_at = None
        challenge.sends_in_window += 1
        if registration_details is not None:
            challenge.registration_details = registration_details
        challenge.save()
        if not send_mail(
            'Your SmartPoultry verification code',
            f'Your SmartPoultry verification code is {code}. It expires in 5 minutes.',
            None, [email],
        ):
            raise EmailDeliveryError('Verification code could not be sent.')
    request.session[SESSION_KEY] = str(challenge.nonce)
    request.session.pop('registration_done', None)


@never_cache
@sensitive_post_parameters('password', 'password2', 'answer_one', 'answer_two')
@require_http_methods(['GET', 'POST'])
def start(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    challenge = _challenge(request).first()
    if challenge and challenge.verified_at and challenge.verified_at > timezone.now() - GRANT_LIFETIME:
        return redirect('register_complete')
    initial = {}
    if challenge:
        initial['email'] = challenge.email
        initial.update({
            field: challenge.registration_details.get(field, '')
            for field in ('first_name', 'last_name', 'username')
        })
    submitted = request.POST if request.method == 'POST' else None
    account_form = AccountForm(submitted, initial=initial)
    recovery_form = RecoverySetupForm(submitted)
    if request.method == 'POST' and all((account_form.is_valid(), recovery_form.is_valid())):
        data = account_form.cleaned_data
        details = {field: data[field] for field in ('first_name', 'last_name', 'username')}
        details['password_hash'] = make_password(data['password'])
        details['recovery'] = recovery_form.hashed_details()
        try:
            _issue_code(request, data['email'], registration_details=details)
        except EMAIL_DELIVERY_ERRORS:
            account_form.add_error('email', 'The verification code could not be sent. Please try again.')
        except ValidationError as error:
            account_form.add_error('email', error)
        else:
            return redirect('register_code')
    return render(request, 'register.html', {
        'account_form': account_form, 'recovery_form': recovery_form,
        'has_challenge': bool(challenge and not challenge.verified_at),
    })


def _code_page(request, challenge, error='', *, sent=False):
    if not challenge:
        return redirect('register')
    return render(request, 'registration_step.html', {
        'step': 'code', 'email': challenge.email, 'error': error, 'sent': sent,
        'final_step': bool(challenge.registration_details),
        'resend_after': max(0, int((_resend_at(challenge) - timezone.now()).total_seconds() + 0.999)),
    })


@never_cache
@sensitive_post_parameters('code', 'digit_1', 'digit_2', 'digit_3', 'digit_4', 'digit_5', 'digit_6')
@require_http_methods(['GET', 'POST'])
def verify(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    if request.method == 'GET':
        challenge = _challenge(request).first()
        if challenge and challenge.verified_at:
            return redirect('register_complete')
        return _code_page(request, challenge, sent=True)

    code = request.POST.get('code') or ''.join(request.POST.get(f'digit_{index}', '') for index in range(1, 7))
    with transaction.atomic():
        challenge = _challenge(request).select_for_update().first()
        if not challenge:
            return redirect('register')
        if challenge.verified_at:
            return redirect('register_complete')
        now = timezone.now()
        if now >= challenge.sent_at + CODE_LIFETIME:
            error = 'This code has expired. Request a new code.'
        elif challenge.attempts >= MAX_ATTEMPTS:
            error = 'Too many incorrect attempts. Request a new code.'
        elif len(code) != 6 or not code.isascii() or not code.isdigit():
            error = 'Enter the six-digit code from your email.'
        elif not constant_time_compare(challenge.code_hash, _hash(challenge.nonce, code)):
            challenge.attempts += 1
            challenge.save(update_fields=['attempts'])
            remaining = MAX_ATTEMPTS - challenge.attempts
            error = (f'Incorrect code. Attempts remaining {remaining}.' if remaining
                     else 'Too many incorrect attempts. Request a new code.')
        elif challenge.registration_details:
            details = challenge.registration_details
            try:
                with transaction.atomic():
                    user = get_user_model().objects.create(
                        email=challenge.email, email_verified_at=now,
                        username=details['username'], password=details['password_hash'],
                        first_name=details['first_name'], last_name=details['last_name'],
                    )
                    AccountRecovery.objects.create(user=user, **details['recovery'])
                    challenge.delete()
            except IntegrityError:
                error = 'That username or email is already registered. Edit your account details to continue.'
            else:
                request.session.cycle_key()
                request.session.pop(SESSION_KEY, None)
                request.session['registration_done'] = True
                return redirect('register_done')
        else:
            # Finish codes sent before registration was switched to details first.
            challenge.verified_at = now
            challenge.code_hash = ''
            challenge.save(update_fields=['verified_at', 'code_hash'])
            request.session.cycle_key()
            return redirect('register_complete')
    return _code_page(request, challenge, error)


@never_cache
@require_POST
def resend(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    challenge = _challenge(request).first()
    if not challenge:
        return redirect('register')
    if challenge.verified_at:
        return redirect('register_complete')
    try:
        _issue_code(request, challenge.email, prior_nonce=str(challenge.nonce))
    except EMAIL_DELIVERY_ERRORS:
        return _code_page(request, challenge, 'The code could not be sent. Please try again.')
    except ValidationError as error:
        return _code_page(request, challenge, error.messages[0])
    return redirect('register_code')


@never_cache
@sensitive_post_parameters('password', 'password2', 'answer_one', 'answer_two')
@require_http_methods(['GET', 'POST'])
def complete(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    verified = _challenge(request).filter(verified_at__gt=timezone.now() - GRANT_LIFETIME, registration_details={})
    challenge = verified.first()
    if not challenge:
        return redirect('register')
    account_form = AccountForm(request.POST or None, verified_email=challenge.email)
    recovery_form = RecoverySetupForm(request.POST or None)
    if request.method == 'POST' and all((account_form.is_valid(), recovery_form.is_valid())):
        data = account_form.cleaned_data.copy()
        data.pop('password2')
        data.pop('email')
        try:
            with transaction.atomic():
                locked = verified.select_for_update().first()
                if not locked or locked.verified_at <= timezone.now() - GRANT_LIFETIME:
                    return redirect('register')
                user = get_user_model().objects.create_user(
                    **data, email=locked.email, email_verified_at=locked.verified_at,
                )
                recovery_form.save(user)
                locked.delete()
        except IntegrityError:
            account_form.add_error(None, 'That username or email is already registered.')
        else:
            request.session.pop(SESSION_KEY, None)
            request.session['registration_done'] = True
            return redirect('register_done')
    return render(request, 'register.html', {
        'verified_email': challenge.email, 'account_form': account_form, 'recovery_form': recovery_form,
    })


@never_cache
@require_http_methods(['GET'])
def done(request):
    if not request.session.get('registration_done'):
        return redirect('register')
    return render(request, 'registration_step.html', {'step': 'done'})
