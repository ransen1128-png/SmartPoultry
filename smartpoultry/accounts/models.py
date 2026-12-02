from uuid import uuid4

from django.db import models, router, transaction
from django.contrib.auth.models import AbstractUser
from django.db.models.functions import Lower


def profile_field(name, default=None):
    def get(account):
        pending = account.__dict__.get('_profile_changes', {})
        if name in pending:
            return pending[name]
        if not account.pk:
            return default
        profile = getattr(account, 'profile_details', None)
        return getattr(profile, name, default)

    def set_value(account, value):
        changes = account.__dict__.setdefault('_profile_changes', {})
        if name == 'farm':
            changes.pop('farm_id', None)
        elif name == 'farm_id':
            changes.pop('farm', None)
        changes[name] = value

    return property(get, set_value)


class UserProfile(AbstractUser):
    """Django credential and access record, retaining the existing account ID."""
    ROLE_CHOICES = [
        ('admin', 'Farm Administrator'),
        ('manager', 'Farm Manager'),
        ('staff', 'Staff Member'),
        ('viewer', 'Viewer Only'),
    ]
    
    first_name = profile_field('first_name', '')
    last_name = profile_field('last_name', '')
    phone = profile_field('phone', '')
    farm = profile_field('farm')
    farm_id = profile_field('farm_id')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='staff')
    is_active_user = models.BooleanField(default=True)
    email_verified_at = models.DateTimeField(null=True, blank=True, editable=False)
    email_verification_pending = models.BooleanField(default=False, editable=False)
    pending_email = models.EmailField(blank=True, editable=False)
    email_change_nonce = models.UUIDField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        creating = self._state.adding
        changes = self.__dict__.get('_profile_changes', {}).copy()
        if not creating and not changes:
            return super().save(*args, **kwargs)

        using = kwargs.get('using') or router.db_for_write(type(self), instance=self)
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            profile_names = {'first_name', 'last_name', 'phone', 'farm', 'farm_id'}
            update_fields = set(update_fields)
            selected = update_fields | ({'farm', 'farm_id'} if {'farm', 'farm_id'} & update_fields else set())
            changes = {name: value for name, value in changes.items() if name in selected}
            kwargs['update_fields'] = update_fields - profile_names
        with transaction.atomic(using=using):
            if update_fields is None or kwargs['update_fields']:
                super().save(*args, **kwargs)
            if creating or changes:
                details, _ = AccountDetails.objects.using(using).update_or_create(account_id=self.pk, defaults=changes)
                self.profile_details = details
        for name in changes:
            self.__dict__.get('_profile_changes', {}).pop(name, None)
    
    def __str__(self):
        return f"{self.get_full_name()} ({self.role})"
    
    class Meta:
        verbose_name_plural = "User Profiles"
        constraints = [
            models.UniqueConstraint(Lower('email'), condition=~models.Q(email=''), name='accounts_unique_email_ci'),
        ]


class AccountDetails(models.Model):
    account = models.OneToOneField(UserProfile, primary_key=True, on_delete=models.CASCADE, related_name='profile_details')
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    farm = models.ForeignKey('core.Farm', on_delete=models.SET_NULL, null=True, blank=True)


class PendingRegistration(models.Model):
    """Temporary registration details held until the email address is verified."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    username = models.CharField(max_length=150)
    email = models.EmailField(db_index=True)
    password_hash = models.CharField(max_length=128)
    question_one = models.CharField(max_length=24)
    question_two = models.CharField(max_length=24)
    answer_one_hash = models.CharField(max_length=256)
    answer_two_hash = models.CharField(max_length=256)
    expires_at = models.DateTimeField(db_index=True)


class RegistrationCode(models.Model):
    email = models.EmailField(unique=True)
    nonce = models.UUIDField(default=uuid4, unique=True)
    code_hash = models.CharField(max_length=64, blank=True)
    sent_at = models.DateTimeField(db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    verified_at = models.DateTimeField(null=True, blank=True)
    time_window_started_at = models.DateTimeField()
    sends_in_window = models.PositiveSmallIntegerField(default=0)
    registration_details = models.JSONField(default=dict, blank=True)


class UserRole(models.Model):
    """Custom user roles for permission management."""
    PERMISSIONS = [
        ('view_dashboard', 'View Dashboard'),
        ('manage_flocks', 'Manage Flocks'),
        ('manage_inventory', 'Manage Inventory'),
        ('manage_finance', 'Manage Finance'),
        ('view_reports', 'View Reports'),
        ('generate_reports', 'Generate Reports'),
        ('manage_users', 'Manage Users'),
        ('system_admin', 'System Administration'),
    ]
    
    name = models.CharField(max_length=50, unique=True)
    permissions = models.ManyToManyField('auth.Permission')
    is_custom = models.BooleanField(default=False)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return self.name
    
    class Meta:
        verbose_name_plural = "User Roles"
