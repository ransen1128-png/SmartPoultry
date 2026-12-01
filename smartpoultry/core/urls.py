"""
URL configuration for SMARTPOULTRY project.
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from . import views
from .measurement_review import review_spur
from .spur_cache_service import service as spur_cache_service, connection_page
from . import business_views
from django.contrib.auth.views import PasswordResetCompleteView
from .password_reset import RequestPasswordResetView, ConfirmPasswordResetView, ResetRequestDoneView
from . import admin_notifications
from notifications.views import notification_preview
from . import recovery_questions
from . import health_records
from . import farm_locations
from .email_verification import resend_registration, verify_email_change, verify_registration
from . import registration

urlpatterns = [
    path('revenue/<int:sale_id>/receipt/',business_views.sales_receipt,name='sales_receipt'),
    path('change-history/',business_views.activity_history,name='activity_history'),
    path('__health/', views.health_check, name='health_check'),
    path('api/spur-cache/<str:action>/', spur_cache_service, name='spur_cache_service'),
    path('rooster-age-estimator/shared-cache/', connection_page, name='spur_cache_connection'),
    path('', views.index, name='index'),
    path('login/', views.index, name='login'),
    path('forgot-password/', RequestPasswordResetView.as_view(), name='forgot_password'),
    path('forgot-password/questions/', recovery_questions.answer_questions, name='recovery_questions'),
    path('forgot-password/new-password/', recovery_questions.change_password, name='question_password_reset'),
    path('forgot-password/sent/', ResetRequestDoneView.as_view(), name='password_reset_done'),
    path('reset-password/<uidb64>/<token>/', ConfirmPasswordResetView.as_view(), name='password_reset_confirm'),
    path('reset-password/complete/', PasswordResetCompleteView.as_view(template_name='password_reset_complete.html'), name='password_reset_complete'),
    path('register/', registration.start, name='register'),
    path('register/code/', registration.verify, name='register_code'),
    path('register/code/resend/', registration.resend, name='register_resend_code'),
    path('register/complete/', registration.complete, name='register_complete'),
    path('register/done/', registration.done, name='register_done'),
    path('register/resend-verification/', resend_registration, name='resend_registration'),
    path('register/verify/<str:token>/', verify_registration, name='verify_registration'),
    path('profile/verify-email/<str:token>/', verify_email_change, name='verify_email_change'),
    path('logout/', views.logout_view, name='logout'),
    path('signed-out/', views.logout_complete, name='logout_complete'),
    path('session-status/', views.session_status, name='session_status'),
    path('admin/', admin.site.urls),
    path('api/accounts/', include('accounts.urls')),
    path('api/flocks/', include('flocks.urls')),
    path('api/inventory/', include('inventory.urls')),
    path('api/revenue/', include('revenue.urls')),
    path('api/expenses/', include('expenses.urls')),
    path('api/analytics/', include('analytics.urls')),
    path('api/reports/', include('reports.urls')),
    path('api/production/', include('production.urls')),
    path('api/notifications/', include('notifications.urls')),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('profile/', views.profile_view, name='profile'),
    path('settings/', views.settings_view, name='settings'),
    path('feedback/', views.feedback_view, name='feedback'),
    path('admin-dashboard/', views.admin_dashboard, name='admin_dashboard'),
    path('admin-dashboard/notifications/', admin_notifications.poll, name='admin_notifications_poll'),
    path('admin-dashboard/password-requests/', admin_notifications.requests_page, name='admin_password_reset_requests'),
    path('admin-dashboard/users/export/', views.admin_export_users, name='admin_export_users'),
    path('admin-dashboard/users/<int:user_id>/toggle/', views.admin_toggle_user, name='admin_toggle_user'),
    path('admin-dashboard/users/<int:user_id>/delete/', views.admin_delete_user, name='admin_delete_user'),
    path('admin-dashboard/users/<int:user_id>/reset-password/', views.admin_reset_user_password, name='admin_reset_user_password'),
    path('admin-dashboard/feedback/', views.admin_feedback, name='admin_feedback'),
    path('admin-dashboard/feedback/<int:feedback_id>/', views.admin_feedback_detail, name='admin_feedback_detail'),
    path('admin-dashboard/feedback/<int:feedback_id>/update/', views.admin_update_feedback, name='admin_update_feedback'),
    path('admin-dashboard/feedback/<int:feedback_id>/delete/', views.admin_delete_feedback, name='admin_delete_feedback'),
    path('flocks/', views.flocks, name='flocks'),
    path('inventory/', views.inventory_view, name='inventory'),
    path('revenue/', views.revenue_view, name='revenue'),
    path('expenses/', views.expenses_view, name='expenses'),
    path('analytics/', views.analytics_view, name='analytics'),
    path('rooster-age-estimator/', views.rooster_age_estimator_view, name='rooster_age_estimator'),
    path('rooster-age-estimator/photos/<int:estimate_id>/', views.rooster_estimate_photo, name='rooster_estimate_photo'),
    path('rooster-age-estimator/<int:estimate_id>/review-spur/', review_spur, name='review_spur_measurement'),
    path('reports/', views.reports_view, name='reports'),
    path('production-records/', views.production_records_view, name='production_records'),
    path('production-records/add/', views.production_record_create, name='production_record_create'),
    path('production-records/<int:record_id>/apply-birds/', views.production_apply_birds, name='production_apply_birds'),
    path('production-records/<int:record_id>/edit/', views.production_record_update, name='production_record_update'),
    path('production-records/<int:record_id>/delete/', views.production_record_delete, name='production_record_delete'),
    path('mortality-records/', views.mortality_records_view, name='mortality_records'),
    path('mortality-records/add/', views.mortality_record_create, name='mortality_record_create'),
    path('mortality-records/<int:record_id>/edit/', views.mortality_record_update, name='mortality_record_update'),
    path('mortality-records/<int:record_id>/delete/', views.mortality_record_delete, name='mortality_record_delete'),
    path('health-records/', health_records.health_records, name='health_records'),
    path('health-records/add/', health_records.health_record_create, name='health_record_create'),
    path('health-records/<int:record_id>/edit/', health_records.health_record_update, name='health_record_update'),
    path('health-records/<int:record_id>/delete/', health_records.health_record_delete, name='health_record_delete'),
    path('forecasting/', views.forecasting_view, name='forecasting'),
    path('scenario-analysis/', views.scenario_analysis_view, name='scenario_analysis'),
    path('notifications/', views.notifications_page, name='notifications_page'),
    path('notifications/preview/', notification_preview, name='notification_preview'),
    path('farm/branches/', views.farm_branches, name='farm_branches'),
    path('farm/locations/', farm_locations.locations_page, name='farm_locations'),
    path('farm/locations/<str:kind>/<int:pk>/', farm_locations.update_location, name='update_farm_location'),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
