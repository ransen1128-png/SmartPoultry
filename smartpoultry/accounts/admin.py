from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from .models import AccountDetails, UserProfile, UserRole


class AccountDetailsInline(admin.StackedInline):
    model = AccountDetails
    max_num = 1


@admin.register(UserProfile)
class UserProfileAdmin(BaseUserAdmin):
    list_display = ('username', 'email', 'role', 'farm', 'is_active_user')
    list_filter = ('role', 'is_active_user', 'created_at')
    inlines = [AccountDetailsInline]
    search_fields = ('username', 'email', 'profile_details__first_name', 'profile_details__last_name')
    fieldsets = (BaseUserAdmin.fieldsets[0], ('Email', {'fields': ('email',)}), *BaseUserAdmin.fieldsets[2:]) + (
        ('Account Access', {'fields': ('role', 'is_active_user')}),
    )

    def get_inline_instances(self, request, obj=None):
        return super().get_inline_instances(request, obj) if obj else []

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        return (*fields, 'email') if obj else fields

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('profile_details__farm')


@admin.register(UserRole)
class UserRoleAdmin(admin.ModelAdmin):
    list_display = ('name', 'is_custom', 'created_at')
    list_filter = ('is_custom', 'created_at')
