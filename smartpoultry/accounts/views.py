from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated,IsAdminUser
from django.db import IntegrityError, transaction
from rest_framework.exceptions import PermissionDenied, ValidationError
from core.account_rules import may_manage_account
from core.email_verification import EMAIL_DELIVERY_ERRORS, request_email_change
from .models import UserProfile, UserRole
from .serializers import UserProfileSerializer, UserRoleSerializer


class UserProfileViewSet(viewsets.ModelViewSet):
    """ViewSet for user management."""
    queryset = UserProfile.objects.all()
    serializer_class = UserProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        permissions=[IsAuthenticated,IsAdminUser] if self.action in ('create','destroy') else [IsAuthenticated]
        return [permission() for permission in permissions]

    def get_queryset(self):
        if self.request.user.is_staff or self.request.user.is_superuser:
            return UserProfile.objects.order_by('pk')
        return UserProfile.objects.filter(pk=self.request.user.pk).order_by('pk')

    def perform_update(self,serializer):
        if serializer.instance.pk!=self.request.user.pk and not may_manage_account(self.request.user,serializer.instance):
            raise PermissionDenied('Only a superuser can change an administrator account.')
        email = serializer.validated_data.pop('email', None)
        try:
            with transaction.atomic():
                serializer.instance = UserProfile.objects.select_for_update().get(pk=serializer.instance.pk)
                account = serializer.save()
                if email is not None and email.lower() != account.email.lower():
                    if not email:
                        raise ValidationError({'email': 'Enter a valid email address.'})
                    request_email_change(self.request, account, email.lower())
        except EMAIL_DELIVERY_ERRORS:
            raise ValidationError({'email': 'The confirmation email could not be sent. Please try again.'})
        except IntegrityError:
            raise ValidationError({'email': 'That username or email is already registered.'})

    def perform_create(self, serializer):
        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError:
            raise ValidationError({'email': 'That username or email is already registered.'})

    def perform_destroy(self,instance):
        if instance.pk==self.request.user.pk:
            raise PermissionDenied('You cannot delete your own account.')
        if not may_manage_account(self.request.user,instance):
            raise PermissionDenied('Only a superuser can delete an administrator account.')
        instance.delete()


class UserRoleViewSet(viewsets.ModelViewSet):
    """ViewSet for user roles."""
    queryset = UserRole.objects.order_by('pk')
    serializer_class = UserRoleSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        permissions=[IsAuthenticated] if self.action in ('list','retrieve') else [IsAuthenticated,IsAdminUser]
        return [permission() for permission in permissions]
