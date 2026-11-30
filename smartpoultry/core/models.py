from django.db import models
from django.conf import settings
from django.contrib.contenttypes.models import ContentType


class StoredFile(models.Model):
    """An uploaded file kept in the database (see core.storage.DatabaseStorage)."""
    name = models.CharField(max_length=255, unique=True)
    content = models.BinaryField()
    size = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class AccountRecovery(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='account_recovery')
    question_one = models.CharField(max_length=24)
    question_two = models.CharField(max_length=24)
    answer_one_hash = models.CharField(max_length=256)
    answer_two_hash = models.CharField(max_length=256)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)


class PasswordResetRequest(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='password_reset_requests')
    status = models.CharField(max_length=12, choices=[('pending', 'Pending'), ('resolved', 'Resolved')], default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='handled_password_resets')

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['user'], condition=models.Q(status='pending'), name='one_pending_password_reset_per_user')]


class SpurPredictionCache(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    cache_key = models.CharField(max_length=64)
    task = models.CharField(max_length=24)
    identity = models.JSONField()
    response = models.JSONField()
    authority = models.CharField(max_length=255, default='local')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user','cache_key','authority'],name='unique_spur_cache_authority')]


class SpurCacheCredential(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    token_digest = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now=True)


class SpurCacheConnection(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    service_url = models.URLField()
    encrypted_token = models.TextField()
    remote_user_id = models.PositiveIntegerField()
    remote_username = models.CharField(max_length=150)
    updated_at = models.DateTimeField(auto_now=True)


class StructuredAddress(models.Model):
    city = models.CharField(max_length=120, blank=True)
    province = models.CharField(max_length=120, blank=True)
    barangay = models.CharField(max_length=120, blank=True)
    sitio = models.CharField('Sitio / Barrio', max_length=120, blank=True)
    latitude = models.DecimalField(max_digits=8, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    confirmed_location_address = models.CharField(max_length=64, blank=True)
    location_suggestions = models.JSONField(default=dict, blank=True)

    class Meta:
        abstract = True

    @property
    def address_needs_completion(self):
        return not all((self.province, self.city, self.barangay))

    @property
    def display_address(self):
        return ', '.join(value for value in (self.sitio, self.barangay, self.city, self.province) if value) or self.address or getattr(self, 'location', '')


class Farm(StructuredAddress):
    """Main farm information model."""
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='owned_farm')
    name = models.CharField(max_length=255)
    location = models.CharField(max_length=255)
    address = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=[('active', 'Active'), ('inactive', 'Inactive')], default='active')
    established_date = models.DateField()
    contact_email = models.EmailField()
    contact_phone = models.CharField(max_length=20)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name

    class Meta:
        verbose_name_plural = "Farms"


class Feedback(models.Model):
    """User feedback and reviews for the system."""
    STATUS_CHOICES = [
        ('new', 'New'),
        ('reviewed', 'Reviewed'),
        ('resolved', 'Resolved'),
        ('archived', 'Archived'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='feedback_items')
    subject = models.CharField(max_length=255)
    message = models.TextField()
    rating = models.PositiveSmallIntegerField(default=5)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='new')
    admin_response = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.subject} ({self.get_status_display()})"

    class Meta:
        ordering = ['-created_at']


class RoosterAgeEstimate(models.Model):
    """Saved rooster age estimate based primarily on spur observations."""
    SPUR_VISIBILITY_CHOICES = [
        ('clear', 'Spurs clearly visible'),
        ('partial', 'Partially visible'),
        ('hidden', 'Hidden or not visible'),
        ('unassessed', 'Not assessed'),
    ]
    SPUR_LENGTH_CHOICES = [
        ('none', 'None visible'),
        ('buds', 'Small buds'),
        ('short', 'Short'),
        ('medium', 'Medium'),
        ('long', 'Long'),
        ('unassessed', 'Not assessed'),
    ]
    SPUR_THICKNESS_CHOICES = [
        ('thin', 'Thin'),
        ('moderate', 'Moderate'),
        ('thick', 'Thick'),
        ('unassessed', 'Not assessed'),
    ]
    POINT_SHAPE_CHOICES = [
        ('rounded', 'Rounded or blunt'),
        ('pointed', 'Sharp pointed'),
        ('worn', 'Worn or irregular'),
        ('unassessed', 'Not assessed'),
    ]
    CURVATURE_CHOICES = [
        ('straight', 'Straight'),
        ('slight', 'Slightly curved'),
        ('curved', 'Strongly curved'),
        ('unassessed', 'Not assessed'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='rooster_age_estimates')
    photo = models.FileField(upload_to='rooster_age_estimates/%Y/%m/', blank=True)
    photo_name = models.CharField(max_length=255, blank=True)
    chicken_detected = models.CharField(
        max_length=20,
        choices=[('yes', 'Yes'), ('no', 'No'), ('unassessed', 'Unable to determine')],
        default='unassessed',
    )
    spur_visibility = models.CharField(max_length=20, choices=SPUR_VISIBILITY_CHOICES, default='unassessed')
    spur_length = models.CharField(max_length=20, choices=SPUR_LENGTH_CHOICES, default='unassessed')
    spur_thickness = models.CharField(max_length=20, choices=SPUR_THICKNESS_CHOICES, default='unassessed')
    spur_point_shape = models.CharField(max_length=20, choices=POINT_SHAPE_CHOICES, default='unassessed')
    spur_curvature = models.CharField(max_length=20, choices=CURVATURE_CHOICES, default='unassessed')
    secondary_clues = models.TextField(blank=True)
    estimated_age_range = models.CharField(max_length=120)
    spur_observations = models.TextField()
    reasoning = models.TextField()
    confidence = models.CharField(max_length=40)
    limitations = models.TextField()
    analysis = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Chicken age estimate for {self.user} - {self.estimated_age_range}"

    class Meta:
        ordering = ['-created_at']


class MutationReceipt(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    scope = models.CharField(max_length=160)
    key = models.CharField(max_length=100)
    request_hash = models.CharField(max_length=64)
    response = models.JSONField()
    status = models.PositiveSmallIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user','scope','key'], name='unique_mutation_receipt')]


class AuditEvent(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='farm_audit_events')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='performed_farm_changes')
    actor_label = models.CharField(max_length=150, blank=True)
    object_type = models.CharField(max_length=100)
    object_id = models.PositiveBigIntegerField()
    action = models.CharField(max_length=20)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    reason = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at','-pk']


class TransactionRecord(models.Model):
    """Immutable ledger entry for financial transactions."""
    TRANSACTION_TYPES = [
        ('income', 'Income'),
        ('expense', 'Expense'),
    ]
    ACTION_TYPES = [
        ('created', 'Created'),
        ('updated', 'Updated'),
        ('deleted', 'Deleted'),
    ]

    transaction_type = models.CharField(max_length=20, choices=TRANSACTION_TYPES)
    action = models.CharField(max_length=20, choices=ACTION_TYPES)
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    description = models.CharField(max_length=255)
    transaction_date = models.DateField()
    source_content_type = models.ForeignKey(ContentType, on_delete=models.SET_NULL, null=True, blank=True)
    source_object_id = models.PositiveBigIntegerField(null=True, blank=True)
    source_label = models.CharField(max_length=255, blank=True)
    notes = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.get_transaction_type_display()} {self.amount} - {self.description}"

    class Meta:
        ordering = ['-created_at']


class Branch(StructuredAddress):
    """Represents a branch/location under a Farm."""
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('inactive', 'Inactive'),
    ]

    farm = models.ForeignKey(Farm, on_delete=models.CASCADE, related_name='branches')
    name = models.CharField(max_length=255)
    location = models.CharField(max_length=255, blank=True)
    address = models.TextField(blank=True)
    contact_number = models.CharField(max_length=50, blank=True)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        from django.db import transaction, router
        from django.utils import timezone
        using = kwargs.get('using') or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            super().save(*args, **kwargs)
            if self.status == 'inactive' and (not kwargs.get('update_fields') or 'status' in kwargs['update_fields']):
                from .audit import record_explicit_change
                for flock in self.flocks.using(using).filter(status='active'):
                    record_explicit_change(flock,{'status':'active'},{'status':'inactive'},'updated')
                self.flocks.using(using).filter(status='active').update(status='inactive', updated_at=timezone.now())

    def __str__(self):
        return f"{self.name} ({self.farm})"

    class Meta:
        verbose_name_plural = "Branches"
        ordering = ['name']
