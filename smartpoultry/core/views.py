import calendar
import logging
import math
import os
from datetime import date, timedelta

from django.conf import settings
from django.shortcuts import get_object_or_404, render, redirect
from django.template.loader import render_to_string
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Count, Min, Q, Sum
from django.db.models.functions import Coalesce, TruncMonth, TruncWeek
from django.http import FileResponse, Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.text import capfirst
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods
from PIL import Image, ImageFilter, ImageOps, ImageStat, UnidentifiedImageError
from accounts.models import AccountDetails
from notifications.utils import create_activity_notification
from .forms import MortalityRecordForm, ProductionRecordForm
from .account_rules import may_manage_account
from .input_rules import EARLIEST_RECORD, is_record_id
from .contact_validation import PHONE_ERROR, valid_contact_phone
from .email_verification import EMAIL_DELIVERY_ERRORS, request_email_change
from .estimator_subject import (
    AGE_UNAVAILABLE, SPUR_DETAIL_REQUIRED, assess_age_range, has_local_spur_evidence, verify_subject,
)
from .models import Feedback, RoosterAgeEstimate, Farm, Branch
from .age_inference import bound_estimator_requests

User = get_user_model()
DEPLOY_MARKER = 'smartpoultry-shared-spur-cache-2026-11-17'
logger=logging.getLogger(__name__)


def health_check(request):
    """Lightweight production diagnostic that avoids templates and database queries.

    Anonymous callers (uptime monitors, Render's probe) get liveness only. The
    detailed payload exposes database host/name and server paths, so it is
    restricted to staff.
    """
    revision = os.getenv('RENDER_GIT_COMMIT')
    release = {'ok': True, 'marker': DEPLOY_MARKER}
    if not is_admin_user(request.user):
        response = JsonResponse(release)
        if revision:
            response['X-SmartPoultry-Revision'] = revision
        return response
    database = settings.DATABASES['default']
    from core.vision_deployment import deployment_status
    from core.vision_api import is_configured, spur_model, spur_backup_model
    static_dirs = [str(path) for path in getattr(settings, 'STATICFILES_DIRS', [])]
    static_sources = {
        'source_logo_exists': any((path / 'images' / 'smartpoultry_logo.svg').exists() for path in getattr(settings, 'STATICFILES_DIRS', [])),
        'collected_logo_exists': (settings.STATIC_ROOT / 'images' / 'smartpoultry_logo.svg').exists(),
    }
    return JsonResponse({
        **release,
        'revision': revision or '',
        'worker_profile':os.getenv('SMARTPOULTRY_WORKER_PROFILE','unconfigured'),
        'vision_deployment':deployment_status(),
        'spur_measurement': {
            'review_editor': True,
            'curved_pixel_measurement': True,
            'physical_length_requires_known_scale': True,
            'gemini_configured': is_configured(),
            'gemini_spur_model': spur_model(),
            'gemini_spur_backup_model': spur_backup_model(),
            'persistent_cache': True,
            'authenticated_shared_cache': True,
        },
        'render': bool(os.getenv('RENDER') or os.getenv('RENDER_EXTERNAL_HOSTNAME')),
        'render_hostname': os.getenv('RENDER_EXTERNAL_HOSTNAME', ''),
        'debug': settings.DEBUG,
        'allowed_hosts': settings.ALLOWED_HOSTS,
        'database_engine': database.get('ENGINE', ''),
        'database_host': database.get('HOST', ''),
        'database_name': str(database.get('NAME', '')),
        'static_url': settings.STATIC_URL,
        'static_root': str(settings.STATIC_ROOT),
        'static_dirs': static_dirs,
        'staticfiles_storage': settings.STORAGES.get('staticfiles', {}).get('BACKEND', ''),
        'whitenoise_use_finders': getattr(settings, 'WHITENOISE_USE_FINDERS', None),
        **static_sources,
    })


def is_admin_user(user):
    return user.is_authenticated and (user.is_staff or user.is_superuser)


def admin_required(view_func):
    """Allow access only to staff or superuser accounts."""
    @login_required(login_url='login')
    def wrapper(request, *args, **kwargs):
        if is_admin_user(request.user):
            return view_func(request, *args, **kwargs)
        return HttpResponseForbidden('You do not have permission to access this page.')
    return wrapper


def index(request):
    """Login page view."""
    if request.user.is_authenticated:
        if is_admin_user(request.user):
            return redirect('admin_dashboard')
        return redirect('dashboard')

    login_error = email_error = password_error = ''
    identifier = ''
    if request.method == 'POST':
        identifier = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')
        if not identifier:
            email_error = 'Email is required.'
        else:
            try:
                validate_email(identifier)
            except ValidationError:
                email_error = 'Enter a valid email address.'
        if not password:
            password_error = 'Password is required.'
        if not email_error and not password_error:
            username = identifier
            if '@' in identifier:
                try:
                    user_obj = User.objects.get(email__iexact=identifier)
                    username = user_obj.username
                except User.MultipleObjectsReturned:
                    return render(request, 'index.html', {
                        'login_error': 'Incorrect email or password. Please try again.',
                        'login_email': identifier,
                    })
                except User.DoesNotExist:
                    username = identifier
            user = authenticate(request, username=username, password=password)
            if user is not None and user.is_active:
                login(request, user)
                if is_admin_user(user):
                    return redirect('admin_dashboard')
                return redirect('dashboard')
            login_error = 'Incorrect email or password. Please try again.'
    return render(request, 'index.html', {'login_error': login_error, 'email_error': email_error,
        'password_error': password_error, 'login_email': identifier})


@require_http_methods(['GET', 'POST'])
def logout_view(request):
    logout(request)
    if 'application/json' in request.headers.get('Accept', ''):
        response = JsonResponse({'logged_out': True})
    else:
        response = render(request, 'logout_complete.html')
    response['Clear-Site-Data'] = '"cache"'
    return response


@require_GET
def logout_complete(request):
    if request.user.is_authenticated:
        return redirect('login')
    return render(request, 'logout_complete.html')


@require_GET
def session_status(request):
    authenticated = request.user.is_authenticated
    response = JsonResponse({'authenticated': authenticated, 'user_id': str(request.user.pk) if authenticated else None})
    if not authenticated:
        # Finish cache removal after the former account document has navigated
        # away; clearing only on the logout response happens too early for bfcache.
        response['Clear-Site-Data'] = '"cache"'
    return response


@login_required(login_url='login')
def dashboard(request):
    """Dashboard view with overview."""
    if is_admin_user(request.user):
        return redirect('admin_dashboard')

    from expenses.models import Expense
    from flocks.models import Flock
    from inventory.models import Inventory
    from production.models import MortalityRecord, ProductionRecord
    from revenue.models import Revenue

    today = timezone.localdate()
    try:
        selected_year = int(request.GET.get('year', today.year))
        selected_month = int(request.GET.get('month', today.month))
        if not EARLIEST_RECORD.year <= selected_year <= 9998 or not 1 <= selected_month <= 12:
            raise ValueError
    except (TypeError, ValueError):
        selected_year, selected_month = today.year, today.month

    current_month_start = date(selected_year, selected_month, 1)
    month_end = current_month_start.replace(day=calendar.monthrange(selected_year, selected_month)[1])
    if selected_month == 12:
        next_month_start = date(selected_year + 1, 1, 1)
    else:
        next_month_start = date(selected_year, selected_month + 1, 1)
    previous_month_start = (current_month_start - timedelta(days=1)).replace(day=1)

    branches = Branch.objects.filter(farm__owner=request.user)
    selected_branch_id = request.GET.get('branch', '')
    selected_branch = branches.filter(pk=selected_branch_id).first() if is_record_id(selected_branch_id) else None

    # Keep the overview in the same branch scope as the metrics and charts.
    branch_summaries = []
    summary_branches = branches.filter(pk=selected_branch.pk) if selected_branch else branches
    for branch in summary_branches:
        branch_flocks = Flock.objects.filter(user=request.user, branch=branch, status='active',quantity__gt=0)
        branch_bird_count = branch_flocks.aggregate(total=Sum('quantity'))['total'] or 0
        branch_flock_count = branch_flocks.count()
        branch_expenses = Expense.objects.filter(user=request.user, branch=branch, date__gte=current_month_start, date__lt=next_month_start)
        branch_expense_total = branch_expenses.aggregate(total=Sum('amount'))['total'] or 0
        branch_revenue = Revenue.objects.filter(user=request.user, branch=branch, date__gte=current_month_start, date__lt=next_month_start)
        branch_revenue_total = branch_revenue.aggregate(total=Sum('total_amount'))['total'] or 0
        branch_profit = branch_revenue_total - branch_expense_total
        branch_summary = {
            'branch': branch,
            'flock_count': branch_flock_count,
            'bird_count': branch_bird_count,
            'expense_total': branch_expense_total,
            'revenue_total': branch_revenue_total,
            'profit': branch_profit,
        }
        branch_summaries.append(branch_summary)

    def records_for_period(model, start, end, **filters):
        queryset = model.objects.filter(
            user=request.user,
            date__gte=start,
            date__lt=end,
            **filters,
        )
        if selected_branch:
            queryset = queryset.filter(branch=selected_branch)
        return queryset

    def decimal_sum(queryset, field):
        return queryset.aggregate(total=Sum(field))['total'] or 0

    def percent_change(current, previous):
        if not previous:
            return None
        return round(((current - previous) / previous) * 100, 1)

    current_revenue = decimal_sum(records_for_period(Revenue, current_month_start, next_month_start), 'total_amount')
    previous_revenue = decimal_sum(
        records_for_period(Revenue, previous_month_start, current_month_start),
        'total_amount',
    )
    current_expenses = decimal_sum(records_for_period(Expense, current_month_start, next_month_start), 'amount')
    previous_expenses = decimal_sum(
        records_for_period(Expense, previous_month_start, current_month_start),
        'amount',
    )
    current_profit = current_revenue - current_expenses
    unassigned_summary = None
    if not selected_branch:
        unassigned_expenses = decimal_sum(
            records_for_period(Expense, current_month_start, next_month_start, branch__isnull=True), 'amount',
        )
        unassigned_revenue = decimal_sum(
            records_for_period(Revenue, current_month_start, next_month_start, branch__isnull=True), 'total_amount',
        )
        if unassigned_expenses or unassigned_revenue:
            unassigned_summary = {
                'expense_total': unassigned_expenses,
                'revenue_total': unassigned_revenue,
                'profit': unassigned_revenue - unassigned_expenses,
            }
    previous_profit = previous_revenue - previous_expenses
    feed_cost = decimal_sum(
        records_for_period(Expense, current_month_start, next_month_start, expense_type='feed'),
        'amount',
    )
    # Undistributed purchase cost remains farm-wide; distributions allocate the
    # original cost to branches without adding a second purchase expense.
    inventory_feed_cost = decimal_sum(Expense.objects.filter(
        user=request.user, expense_type='feed', category='inventory',
        date__gte=current_month_start, date__lt=next_month_start,
    ), 'amount')
    production_total = decimal_sum(
        records_for_period(ProductionRecord, current_month_start, next_month_start, product_type='eggs'),
        'quantity',
    )
    meat_production = list(
        records_for_period(ProductionRecord,current_month_start,next_month_start,product_type='meat_ready')
        .order_by('unit').values('unit').annotate(total=Sum('quantity'))
    )
    mortality_total = records_for_period(MortalityRecord, current_month_start, next_month_start).aggregate(
        total=Sum('quantity')
    )['total'] or 0
    active_flocks_query = Flock.objects.filter(user=request.user, status='active',quantity__gt=0)
    if selected_branch:
        active_flocks_query = active_flocks_query.filter(branch=selected_branch)
    total_birds = active_flocks_query.aggregate(total=Sum('quantity'))['total'] or 0
    active_flocks = active_flocks_query.count()
    from .mortality import monthly_population
    mortality_population = monthly_population(request.user, current_month_start, next_month_start, selected_branch)
    mortality_rate = None
    if not mortality_total:
        mortality_rate = 0
    elif mortality_population >= mortality_total:
        mortality_rate = round((mortality_total / mortality_population) * 100, 2)
    feed_stock = decimal_sum(Inventory.objects.filter(user=request.user, item_type='feed'), 'quantity')
    from inventory.quantities import measurement_totals
    feed_stock_by_unit=measurement_totals(Inventory.objects.filter(user=request.user,item_type='feed'))
    feed_expense_share = round((feed_cost / current_expenses) * 100, 1) if current_expenses else 0

    chart_months = []
    for offset in range(5, -1, -1):
        month_index = selected_month - 1 - offset
        chart_months.append(date(selected_year + month_index // 12, month_index % 12 + 1, 1))
    trend_start = chart_months[0]

    def month_key(value):
        return value.date() if hasattr(value, 'date') else value

    revenue_by_month = {
        month_key(item['month']): item['total'] or 0
        for item in records_for_period(Revenue, trend_start, next_month_start)
        .annotate(month=TruncMonth('date'))
        .values('month')
        .annotate(total=Sum('total_amount'))
    }
    expenses_by_month = {
        month_key(item['month']): item['total'] or 0
        for item in records_for_period(Expense, trend_start, next_month_start)
        .annotate(month=TruncMonth('date'))
        .values('month')
        .annotate(total=Sum('amount'))
    }
    feed_by_month = {
        month_key(item['month']): item['total'] or 0
        for item in records_for_period(Expense, trend_start, next_month_start, expense_type='feed')
        .annotate(month=TruncMonth('date'))
        .values('month')
        .annotate(total=Sum('amount'))
    }

    revenue_values = [float(revenue_by_month.get(month, 0)) for month in chart_months]
    expense_values = [float(expenses_by_month.get(month, 0)) for month in chart_months]
    feed_values = [float(feed_by_month.get(month, 0)) for month in chart_months]
    profit_values = [revenue_values[index] - expense_values[index] for index in range(len(chart_months))]

    latest_notification = 'No recent notifications'
    try:
        from notifications.models import Notification
        notification = Notification.objects.filter(user=request.user).first()
        if notification:
            latest_notification = notification.title
    except Exception:
        pass

    earliest_dates = [
        model.objects.filter(user=request.user).aggregate(first_date=Min('date'))['first_date']
        for model in (Revenue, Expense, ProductionRecord, MortalityRecord)
    ]
    earliest_year = min((value.year for value in earliest_dates if value), default=today.year)
    context = {
        'recent_notifications': Notification.objects.filter(user=request.user)[:4],
        'date_range_label': current_month_start.strftime('%B %Y'),
        'selected_period_label': current_month_start.strftime('%B %Y'),
        'branches': branches,
        'selected_branch': selected_branch,
        'selected_month': selected_month,
        'selected_year': selected_year,
        'report_month_start': current_month_start,
        'report_month_end': today if current_month_start <= today < month_end else month_end,
        'month_options': [(month, calendar.month_name[month]) for month in range(1, 13)],
        'year_options': reversed(range(max(earliest_year, EARLIEST_RECORD.year), min(today.year, 9998) + 1)),
        'metrics': {
            'revenue': current_revenue,
            'revenue_change': percent_change(current_revenue, previous_revenue),
            'expenses': current_expenses,
            'expenses_change': percent_change(current_expenses, previous_expenses),
            'profit': current_profit,
            'profit_change': percent_change(current_profit, previous_profit),
            'cash_flow': current_profit,
            'feed_cost': feed_cost,
            'inventory_feed_cost': inventory_feed_cost,
            'feed_expense_share': feed_expense_share,
            'mortality_rate': mortality_rate,
            'mortality_total': mortality_total,
            'mortality_population': mortality_population,
            'total_birds': total_birds,
            'active_flocks': active_flocks,
            'production_total': production_total,
            'meat_production': meat_production,
            'feed_stock': feed_stock,
            'feed_stock_by_unit': feed_stock_by_unit,
            'latest_notification': latest_notification,
        },
        'chart_data': {
            'labels': [capfirst(month.strftime('%b')) for month in chart_months],
            'revenue': revenue_values,
            'expenses': expense_values,
            'profit': profit_values,
            'feed': feed_values,
        },
        'branch_summaries': branch_summaries,
        'unassigned_summary': unassigned_summary,
    }
    return render(request, 'dashboard.html', context)


@login_required(login_url='login')
def profile_view(request):
    """Manage the signed-in user's profile."""
    if request.method == 'POST':
        user = request.user
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip()
        phone = request.POST.get('phone', '').strip()

        if not username or not email:
            messages.error(request, 'Username and email are required.')
        elif phone and not valid_contact_phone(phone):
            messages.warning(request, PHONE_ERROR)
        elif User.objects.exclude(pk=user.pk).filter(username=username).exists():
            messages.error(request, 'That username is already taken.')
        elif email.lower() != user.email.lower() and User.objects.exclude(pk=user.pk).filter(email__iexact=email).exists():
            messages.error(request, 'That email is already registered.')
        else:
            values = {
                'username': username, 'email': email, 'phone': phone,
                'first_name': request.POST.get('first_name', '').strip(),
                'last_name': request.POST.get('last_name', '').strip(),
            }
            # Check only changed fields, so older account details can still be corrected.
            changed = {name: value for name, value in values.items() if value != getattr(user, name)}
            errors = []
            for name, value in changed.items():
                model = User if name in ('username', 'email') else AccountDetails
                field = model._meta.get_field(name)
                try:
                    field.clean(value, user)
                except ValidationError as error:
                    errors.append(f"{field.verbose_name.capitalize()}: {' '.join(error.messages)}")
            if errors:
                messages.error(request, ' '.join(errors))
            else:
                new_email = changed.pop('email', '').lower()
                try:
                    with transaction.atomic():
                        account = User.objects.select_for_update().get(pk=user.pk)
                        for name, value in changed.items():
                            setattr(account, name, value)
                        if changed:
                            account.save(update_fields=changed)
                        if new_email and new_email != account.email.lower():
                            request_email_change(request, account, new_email)
                            messages.success(request, 'Check your new email for a confirmation link. Your current email stays active until you confirm.')
                        else:
                            messages.success(request, 'Profile updated successfully.')
                except EMAIL_DELIVERY_ERRORS:
                    messages.error(request, 'The confirmation email could not be sent. Please try again.')
                except IntegrityError:
                    messages.error(request, 'That username or email is already registered.')
                else:
                    return redirect('profile')

    return render(request, 'profile.html')


@login_required(login_url='login')
def settings_view(request):
    """Account settings for password and notification preferences."""
    requested_tab = request.POST.get('action') if request.method == 'POST' else request.GET.get('tab')
    active_settings_tab = 'notifications' if requested_tab == 'notifications' else 'security'
    preference = None
    password_mismatch = False
    try:
        from notifications.models import NotificationPreference
        preference, _ = NotificationPreference.objects.get_or_create(user=request.user)
    except Exception:
        preference = None

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'notifications' and preference:
            preference.email_alerts = request.POST.get('email_alerts') == 'on'
            preference.email_notifications = request.POST.get('email_notifications') == 'on'
            preference.in_app_notifications = request.POST.get('in_app_notifications') == 'on'
            preference.push_notifications = request.POST.get('push_notifications') == 'on'
            preference.save()
            messages.success(request, 'Notification settings updated.')
            return redirect(reverse('settings') + '?tab=notifications')

        if action == 'password':
            current_password = request.POST.get('current_password', '')
            new_password = request.POST.get('new_password', '')
            confirm_password = request.POST.get('confirm_password', '')

            if not request.user.check_password(current_password):
                messages.error(request, 'Current password is incorrect.')
            elif new_password != confirm_password:
                password_mismatch = True
            else:
                try:
                    validate_password(new_password, request.user)
                except ValidationError as exc:
                    messages.error(request, ' '.join(exc.messages))
                else:
                    request.user.set_password(new_password)
                    request.user.save()
                    update_session_auth_hash(request, request.user)
                    messages.success(request, 'Password updated successfully.')
                    return redirect('settings')

    return render(request, 'settings.html', {'preference': preference, 'password_mismatch': password_mismatch,
        'active_settings_tab': active_settings_tab})


@login_required(login_url='login')
def feedback_view(request):
    """Allow users to submit feedback or reviews."""
    if request.method == 'POST':
        subject = request.POST.get('subject', '').strip()
        message = request.POST.get('message', '').strip()
        rating = request.POST.get('rating', '5')

        if not subject or not message:
            messages.error(request, 'Subject and message are required.')
        elif len(subject) > 255:
            messages.error(request, 'The subject can have at most 255 characters.')
        else:
            try:
                rating = max(1, min(5, int(rating)))
            except ValueError:
                rating = 5
            Feedback.objects.create(
                user=request.user,
                subject=subject,
                message=message,
                rating=rating,
            )
            messages.success(request, 'Thank you. Your feedback was submitted.')
            return redirect('feedback')

    feedback_items = Feedback.objects.filter(user=request.user)
    return render(request, 'feedback.html', {'feedback_items': feedback_items})


@login_required(login_url='login')
def farm_branches(request):
    """List and create branches for the user's farm."""
    from .branch_management import (
        ADDRESS_COMPONENT_ERROR, ADDRESS_FIELDS, branch_context, branch_page, multiple_address_values,
    )
    from .farm_locations import address_changed, address_key, location_entry, lookup_after_save

    farm = None
    try:
        farm = request.user.owned_farm
    except Farm.DoesNotExist:
        messages.info(request, 'You need a farm profile before managing branches.')

    if request.method == 'POST':
        if farm is None:
            farm_name = request.POST.get('farm_name', '').strip()
            farm_location = request.POST.get('farm_location', '').strip()
            established_date = request.POST.get('established_date', '').strip()
            try:
                farm_date = date.fromisoformat(established_date)
            except ValueError:
                farm_date = None
            contact_email = request.POST.get('contact_email', '').strip()
            contact_phone = request.POST.get('contact_phone', '').strip()
            address_parts = {field: request.POST.get(field, '').strip() for field in ADDRESS_FIELDS}

            if not farm_name or not established_date or not contact_email or not contact_phone:
                messages.error(request, 'All farm profile fields are required.')
            elif farm_date is None:
                messages.error(request, 'Enter a valid farm establishment date.')
            elif farm_date > timezone.localdate():
                messages.error(request, 'The farm establishment date cannot be in the future.')
            elif any(multiple_address_values(part) for part in address_parts.values()):
                messages.error(request, ADDRESS_COMPONENT_ERROR)
            elif any(len(part) > 120 for part in address_parts.values()):
                messages.error(request, 'Each address field must be at most 120 characters.')
            elif any(address_parts.values()) and not all(address_parts[field] for field in ADDRESS_FIELDS[:3]):
                messages.error(request, 'Enter city, province, and barangay for the farm address.')
            elif not valid_contact_phone(contact_phone):
                messages.warning(request, PHONE_ERROR)
            else:
                try:
                    farm = Farm.objects.create(
                        owner=request.user,
                        name=farm_name,
                        location=farm_location,
                        established_date=farm_date,
                        contact_email=contact_email,
                        contact_phone=contact_phone,
                        address=request.POST.get('farm_address', '').strip(),
                        **address_parts,
                    )
                    lookup_after_save(farm)
                    messages.success(request, 'Farm profile created successfully. You can now add branches.')
                    return redirect('farm_branches')
                except Exception:
                    messages.error(request, 'Unable to create farm profile. Please check your input.')
        else:
            if request.POST.get('action') == 'update_farm_address':
                json_request = 'application/json' in request.headers.get('Accept', '')
                error = ''
                address = {field: request.POST.get(field, '').strip() for field in ADDRESS_FIELDS}
                if any(multiple_address_values(part) for part in address.values()):
                    error = ADDRESS_COMPONENT_ERROR
                elif any(len(part) > 120 for part in address.values()) or not all(address[field] for field in ADDRESS_FIELDS[:3]):
                    error = 'Enter one province, city or municipality, and barangay, each up to 120 characters.'
                else:
                    with transaction.atomic():
                        farm = get_object_or_404(Farm.objects.select_for_update(), pk=farm.pk, owner=request.user)
                        previous_address = address_key(farm)
                        for field, value in address.items():
                            setattr(farm, field, value)
                        changed = address_changed(farm, previous_address)
                        farm.save(update_fields=[*address, 'confirmed_location_address', 'location_suggestions', 'updated_at'])
                        if changed and not (json_request and request.headers.get('X-Farm-Live-Lookup') == '1'):
                            lookup_after_save(farm)
                    if json_request:
                        context = branch_context(request, farm, query=request.POST.get('q', ''),
                                                 status=request.POST.get('status_filter', ''))
                        return JsonResponse({'message': 'Farm address updated successfully.',
                            'location': location_entry(farm, 'farm'), 'query': context['query'],
                            'status_filter': context['status_filter'], 'has_branches': context['has_branches'],
                            'html': render_to_string('includes/farm_branch_list.html', context, request=request)})
                    messages.success(request, 'Farm address updated successfully.')
                    return redirect('farm_branches')
                if json_request:
                    return JsonResponse({'error': error}, status=400)
                messages.error(request, error)
                return render(request, 'farm_branches.html', branch_context(request, farm))

    if farm:
        return branch_page(request, farm)
    return render(request, 'farm_branches.html', branch_context(request, farm))


def filtered_users(request):
    """Users matching the Admin Dashboard search and status filter."""
    query = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()
    users = User.objects.select_related('profile_details').annotate(
        admin_farm_name=Coalesce('owned_farm__name', 'profile_details__farm__name'),
    ).order_by('id')
    if query:
        users = users.filter(
            Q(username__icontains=query) |
            Q(email__icontains=query) |
            Q(profile_details__first_name__icontains=query) |
            Q(profile_details__last_name__icontains=query) |
            Q(profile_details__farm__name__icontains=query) | Q(owned_farm__name__icontains=query)
        )
    if status == 'active':
        users = users.filter(is_active=True, is_active_user=True)
    elif status == 'inactive':
        users = users.filter(Q(is_active=False) | Q(is_active_user=False))
    return users, query, status


@admin_required
def admin_dashboard(request):
    """Admin dashboard for user accounts and feedback management."""
    users, query, status = filtered_users(request)
    users = list(users)
    for account in users:
        account.locked = not may_manage_account(request.user, account)
    feedback_items = Feedback.objects.select_related('user').all()[:10]
    stats = {
        'total_users': User.objects.count(),
        'active_users': User.objects.filter(is_active=True, is_active_user=True).count(),
        'inactive_users': User.objects.filter(Q(is_active=False) | Q(is_active_user=False)).count(),
        'new_feedback': Feedback.objects.filter(status='new').count(),
        'new_users_today': User.objects.filter(date_joined__date=timezone.localdate()).count(),
    }
    feedback_status_counts = Feedback.objects.values('status').annotate(total=Count('id'))

    return render(request, 'admin_dashboard.html', {
        'managed_users': users,
        'feedback_items': feedback_items,
        'feedback_status_counts': feedback_status_counts,
        'stats': stats,
        'query': query,
        'status': status,
    })


@admin_required
@require_GET
def admin_export_users(request):
    """Download the listed users as CSV, using the current search and status filter."""
    import csv

    def safe(value):
        # Stop spreadsheet programs from running user-entered text as a formula.
        text = str(value or '')
        return "'" + text if text.lstrip().startswith(('=', '+', '-', '@', '\t', '\r')) else text

    users, _, _ = filtered_users(request)
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="smartpoultry_users_{timezone.localdate()}.csv"'
    response.write('\ufeff')  # Lets Excel read accented names correctly.
    writer = csv.writer(response)
    writer.writerow(['ID', 'Username', 'Name', 'Email', 'Phone', 'Role', 'Farm Name', 'Status', 'Admin', 'Registered Date', 'Last Login'])
    for account in users:
        administrator = account.is_staff or account.is_superuser
        writer.writerow([
            account.pk, safe(account.username), safe(account.get_full_name()), safe(account.email), safe(account.phone),
            'Administrator' if administrator else 'Poultry Farm Owner', safe(account.admin_farm_name),
            'Active' if account.is_active and account.is_active_user else 'Inactive',
            'Superuser' if account.is_superuser else 'Staff' if account.is_staff else '',
            timezone.localtime(account.date_joined).strftime('%Y-%m-%d'),
            timezone.localtime(account.last_login).strftime('%Y-%m-%d %H:%M') if account.last_login else '',
        ])
    return response


@admin_required
@transaction.atomic
def admin_toggle_user(request, user_id):
    if request.method != 'POST':
        return redirect('admin_dashboard')

    target_user = get_object_or_404(User.objects.select_for_update(), pk=user_id)
    if target_user.pk == request.user.pk:
        messages.error(request, 'You cannot deactivate your own account.')
    elif not may_manage_account(request.user, target_user):
        messages.error(request, 'Only a superuser can activate or deactivate an administrator.')
    else:
        activate = request.POST.get('action') == 'activate'
        target_user.is_active = activate and not target_user.email_verification_pending
        target_user.is_active_user = activate
        target_user.save(update_fields=['is_active', 'is_active_user', 'updated_at'])
        if activate and target_user.email_verification_pending:
            messages.info(request, 'This account is awaiting email verification.')
        else:
            messages.success(request, f"{target_user.username} has been {'activated' if activate else 'deactivated'}.")
    return redirect('admin_dashboard')


@admin_required
def admin_delete_user(request, user_id):
    if request.method != 'POST':
        return redirect('admin_dashboard')

    target_user = get_object_or_404(User, pk=user_id)
    if target_user.pk == request.user.pk:
        messages.error(request, 'You cannot delete your own account.')
    elif not may_manage_account(request.user, target_user):
        messages.error(request, 'Only a superuser can delete an administrator.')
    else:
        username = target_user.username
        target_user.delete()
        messages.success(request, f'{username} was deleted.')
    return redirect('admin_dashboard')


@admin_required
@sensitive_post_parameters('new_password', 'confirm_password', 'answer_one', 'answer_two')
def admin_reset_user_password(request, user_id):
    target_user = get_object_or_404(User, pk=user_id)
    if not request.user.is_superuser and (target_user.is_staff or target_user.is_superuser):
        return HttpResponseForbidden('Only a superuser can reset an administrator password.')
    from .models import PasswordResetRequest
    pending_requests = PasswordResetRequest.objects.filter(user=target_user, status='pending')
    identity_required = pending_requests.exists()
    from .models import AccountRecovery
    from .recovery_questions import verify_answers, question_labels
    recovery_profile = AccountRecovery.objects.filter(user=target_user).first()
    if request.method == 'POST':
        new_password = request.POST.get('new_password', '')
        confirm_password = request.POST.get('confirm_password', '')

        answers_verified = True
        if recovery_profile:
            from django.db import transaction
            with transaction.atomic():
                recovery_profile = AccountRecovery.objects.select_for_update().get(pk=recovery_profile.pk)
                answers_verified = verify_answers(recovery_profile, request.POST.get('answer_one', '')[:200], request.POST.get('answer_two', '')[:200])
        if not answers_verified:
            messages.error(request, 'Recovery answers could not be verified. After five incorrect attempts, wait 15 minutes.')
        elif not recovery_profile and identity_required and request.POST.get('identity_verified') != 'yes':
            messages.error(request, 'Verify the user through their existing contact details before resetting the password.')
        elif new_password != confirm_password:
            messages.error(request, 'Passwords do not match.')
        else:
            try:
                validate_password(new_password, target_user)
            except ValidationError as exc:
                messages.error(request, ' '.join(exc.messages))
            else:
                from django.db import transaction
                with transaction.atomic():
                    target_user = User.objects.select_for_update().get(pk=target_user.pk)
                    target_user.set_password(new_password)
                    target_user.save(update_fields=['password'])
                    pending_requests.update(status='resolved', resolved_at=timezone.now(), resolved_by=request.user)
                messages.success(request, f'Password reset for {target_user.username}.')
                return redirect('admin_dashboard')

    return render(request, 'admin_reset_password.html', {'target_user': target_user, 'identity_required': identity_required, 'has_recovery_questions': bool(recovery_profile), 'question_labels': question_labels(recovery_profile)})


@admin_required
def admin_feedback(request):
    feedback_items = Feedback.objects.select_related('user').all()
    status = request.GET.get('status', '').strip()
    if status:
        feedback_items = feedback_items.filter(status=status)
    return render(request, 'admin_feedback.html', {
        'feedback_items': feedback_items,
        'status': status,
        'status_choices': Feedback.STATUS_CHOICES,
    })


@admin_required
def admin_feedback_detail(request, feedback_id):
    """Read one feedback item and respond to it."""
    feedback = get_object_or_404(Feedback.objects.select_related('user'), pk=feedback_id)
    if request.method == 'POST':
        feedback.status = request.POST.get('status', feedback.status)
        feedback.admin_response = request.POST.get('admin_response', '').strip()
        feedback.save()
        messages.success(request, 'Feedback response saved.')
        return redirect('admin_feedback_detail', feedback_id=feedback.id)

    return render(request, 'admin_feedback_detail.html', {
        'feedback': feedback,
        'status_choices': Feedback.STATUS_CHOICES,
    })


@admin_required
def admin_update_feedback(request, feedback_id):
    if request.method != 'POST':
        return redirect('admin_feedback')

    feedback = get_object_or_404(Feedback, pk=feedback_id)
    feedback.status = request.POST.get('status', feedback.status)
    feedback.admin_response = request.POST.get('admin_response', '').strip()
    feedback.save()
    messages.success(request, 'Feedback updated.')
    return redirect('admin_feedback')


@admin_required
def admin_delete_feedback(request, feedback_id):
    if request.method == 'POST':
        feedback = get_object_or_404(Feedback, pk=feedback_id)
        feedback.delete()
        messages.success(request, 'Feedback deleted.')
    return redirect('admin_feedback')


@login_required(login_url='login')
def flocks(request):
    """Flocks management view."""
    branches = []
    try:
        branches = list(request.user.owned_farm.branches.all())
    except Farm.DoesNotExist:
        pass
    return render(request, 'flocks.html', {'branches': branches})


@login_required(login_url='login')
def inventory_view(request):
    """Inventory management view."""
    branches = []
    try:
        branches = list(request.user.owned_farm.branches.filter(status='active'))
    except Farm.DoesNotExist:
        pass
    return render(request, 'inventory.html', {
        'branches': branches,
        'today': timezone.localdate(),
    })


@login_required(login_url='login')
def revenue_view(request):
    """Revenue tracking view."""
    branches = []
    try:
        branches = list(request.user.owned_farm.branches.all())
    except Farm.DoesNotExist:
        pass
    return render(request, 'revenue.html', {'branches': branches})


@login_required(login_url='login')
def expenses_view(request):
    """Expenses tracking view."""
    branches = []
    try:
        branches = list(request.user.owned_farm.branches.all())
    except Farm.DoesNotExist:
        pass
    return render(request, 'expenses.html', {'branches': branches})


@login_required(login_url='login')
def analytics_view(request):
    """Analytics and predictions view."""
    from analytics.forecast_charts import aligned_forecasts
    from analytics.models import Prediction
    from expenses.models import Expense
    from production.models import ProductionRecord
    from revenue.models import Revenue

    today = timezone.localdate()
    current_month_start = today.replace(day=1)

    def add_months(value, months):
        month_index = value.month - 1 + months
        year = value.year + month_index // 12
        month = month_index % 12 + 1
        return value.replace(year=year, month=month, day=1)

    def month_key(value):
        return value.date() if hasattr(value, 'date') else value

    def trend_forecast(values, periods):
        numeric_values = [float(value) for value in values if value is not None]
        if not numeric_values:
            return [0 for _ in range(periods)]
        if len(numeric_values) == 1:
            return [round(numeric_values[0], 2) for _ in range(periods)]

        recent_window = numeric_values[-3:] if len(numeric_values) >= 3 else numeric_values
        baseline = sum(recent_window) / len(recent_window)
        slope = (numeric_values[-1] - numeric_values[0]) / max(len(numeric_values) - 1, 1)
        return [round(max(0, baseline + slope * step), 2) for step in range(1, periods + 1)]

    history_start = add_months(current_month_start, -5)
    future_months = [add_months(current_month_start, offset) for offset in range(1, 7)]
    history_months = [add_months(history_start, offset) for offset in range(6)]
    chart_months = [add_months(current_month_start, offset) for offset in range(-6, 6)]

    revenue_by_month = {
        month_key(item['month']): item['total'] or 0
        for item in Revenue.objects.filter(
            user=request.user, date__gte=add_months(chart_months[0], -6), date__lte=today,
        )
        .annotate(month=TruncMonth('date'))
        .values('month')
        .annotate(total=Sum('total_amount'))
    }
    expense_by_month = {
        month_key(item['month']): item['total'] or 0
        for item in Expense.objects.filter(user=request.user, date__gte=chart_months[0], date__lte=today)
        .annotate(month=TruncMonth('date'))
        .values('month')
        .annotate(total=Sum('amount'))
    }

    # An unfinished month or week would look like a sudden drop, so projections use completed
    # periods. A farm that has recorded only in the current period still gets a projection.
    completed_months = [month for month in history_months if month < current_month_start]
    has_completed = any(month in revenue_by_month or month in expense_by_month for month in completed_months)
    projection_months = completed_months if has_completed else history_months
    revenue_forecast_source = [
        float(revenue_by_month[month])
        for month in projection_months
        if month in revenue_by_month
    ]
    expense_forecast_source = [float(expense_by_month.get(month, 0)) for month in projection_months]
    predicted_revenue = trend_forecast(revenue_forecast_source, 6)
    predicted_expenses = trend_forecast(expense_forecast_source, 6)
    predicted_profit = [
        round(predicted_revenue[index] - predicted_expenses[index], 2)
        for index in range(len(future_months))
    ]

    profit_by_month = {
        month: revenue_by_month.get(month, 0) - expense_by_month.get(month, 0)
        for month in chart_months if month in revenue_by_month or month in expense_by_month
    }

    def chart_projection(periods, actuals):
        completed = [actuals[period] for period in periods[:6] if period in actuals]
        source = completed or [actuals[period] for period in periods[6:7] if period in actuals]
        return dict(zip(periods[6:], trend_forecast(source, 6))) if source else {}

    revenue_projection = chart_projection(chart_months, revenue_by_month)
    expense_projection = chart_projection(chart_months, expense_by_month)
    monthly_forecasts = aligned_forecasts(request.user, 'analytics', chart_months, {
        'revenue': revenue_projection,
        'expenses': expense_projection,
        'profit': {
            month: round(revenue_projection.get(month, 0) - expense_projection.get(month, 0), 2)
            for month in revenue_projection.keys() | expense_projection.keys()
        },
    })
    revenue_forecasts = monthly_forecasts['revenue'].copy()
    recalculated_revenue = [False] * len(chart_months)
    for index, month in enumerate(chart_months[:6]):
        if month not in revenue_by_month or revenue_forecasts[index] is not None:
            continue
        earlier_months = [add_months(month, offset) for offset in range(-6, 0)]
        earlier_revenue = [revenue_by_month[period] for period in earlier_months if period in revenue_by_month]
        if earlier_revenue:
            revenue_forecasts[index] = trend_forecast(earlier_revenue, 1)[0]
            recalculated_revenue[index] = True
    current_week = today - timedelta(days=today.weekday())
    chart_weeks = [current_week + timedelta(weeks=offset) for offset in range(-6, 6)]
    production_by_week = {
        month_key(row['week']): row['total']
        for row in ProductionRecord.objects.filter(
            user=request.user, product_type='eggs', date__range=(chart_weeks[0], today),
        ).annotate(week=TruncWeek('date')).order_by().values('week').annotate(total=Sum('quantity'))
    }
    production_projection = chart_projection(chart_weeks, production_by_week)
    production_forecasts = aligned_forecasts(
        request.user, 'analytics', chart_weeks, {'eggs': production_projection},
    )
    recent_weeks = [production_by_week.get(week, 0) for week in chart_weeks[1:7]]
    completed_weeks = recent_weeks[:-1]
    predicted_production = trend_forecast(completed_weeks if any(completed_weeks) else recent_weeks, 6)

    method = 'Recent-trend projection from completed periods'
    for index, forecast_month in enumerate(future_months):
        Prediction.objects.update_or_create(
            user=request.user,
            prediction_type='profit',
            forecast_date=forecast_month,
            defaults={
                'predicted_value': predicted_profit[index],
                'method': method,
                'accuracy_percentage': 0,
            },
        )
        Prediction.objects.update_or_create(
            user=request.user,
            prediction_type='eggs',
            forecast_date=forecast_month,
            defaults={
                'predicted_value': predicted_production[index],
                'method': method,
                'accuracy_percentage': 0,
            },
        )

    latest_predictions = Prediction.objects.filter(
        user=request.user,
        prediction_type__in=['profit', 'eggs'],
        forecast_date__in=future_months,
    ).order_by('forecast_date', 'prediction_type')

    # The table presents recorded outcomes, not generated future predictions.
    recorded_revenue = revenue_by_month
    recorded_expenses = expense_by_month
    actual_records = [
        {'date':month,'type':'Profit','value':recorded_revenue.get(month,0)-recorded_expenses.get(month,0),
         'unit':'PHP','source':'Recorded revenue minus recorded expenses'}
        for month in history_months if month in recorded_revenue or month in recorded_expenses
    ]
    actual_records.extend(
        {'date':month_key(row['month']),'type':'Egg Production','value':row['total'],
         'unit':row['unit'],'source':'Production records'}
        for row in ProductionRecord.objects.filter(user=request.user,product_type='eggs',date__gte=history_start,date__lte=today)
        .annotate(month=TruncMonth('date')).order_by().values('month','unit').annotate(total=Sum('quantity'))
    )
    actual_records.sort(key=lambda row:row['date'],reverse=True)

    def actual_series(periods, values):
        return [float(values[period]) if period in values else None for period in periods]

    month_labels = [capfirst(month.strftime('%b %Y')) for month in chart_months]
    chart_data = {
        'actualVsPredicted': {
            'labels': month_labels,
            'actualRevenue': actual_series(chart_months, revenue_by_month),
            'predictedRevenue': revenue_forecasts,
            'recalculatedRevenue': recalculated_revenue,
        },
        'profit': {
            'labels': month_labels,
            'actual': actual_series(chart_months, profit_by_month),
            'predicted': monthly_forecasts['profit'],
        },
        'expenses': {
            'labels': month_labels,
            'actual': actual_series(chart_months, expense_by_month),
            'predicted': monthly_forecasts['expenses'],
        },
        'production': {
            'labels': [f'{week:%b} {week.day}, {week:%Y}' for week in chart_weeks],
            'actual': actual_series(chart_weeks, production_by_week),
            'predicted': production_forecasts['eggs'],
        },
    }

    return render(request, 'analytics.html', {
        'chart_data': chart_data,
        'latest_predictions': latest_predictions,
        'actual_records': actual_records,
        'prediction_method': method,
    })


def analyze_rooster_photo(photo):
    try:
        photo.seek(0)
        with Image.open(photo) as image:
            from core.free_inference import enabled,check_image_size
            if enabled():
                try:check_image_size(image)
                except ValueError as error:
                    return {'quality':'unreadable','summary':str(error),'penalty':2,'too_large':True}
            # Report upright dimensions so overlays match the detectors' coordinates.
            image = ImageOps.exif_transpose(image).convert('L')
            width, height = image.size
            image.thumbnail((512, 512))
            stat = ImageStat.Stat(image)
            brightness = stat.mean[0]
            contrast = stat.stddev[0]
            # Exclude the filter's outer border so a flat image cannot appear sharp.
            sharpness = 0
            if min(image.size) >= 3:
                edges = image.filter(ImageFilter.FIND_EDGES)
                interior = edges.crop((1, 1, edges.width - 1, edges.height - 1))
                sharpness = ImageStat.Stat(interior).stddev[0]
    except (UnidentifiedImageError, OSError, ValueError, ZeroDivisionError,Image.DecompressionBombError):
        photo.seek(0)
        return {
            'quality': 'unreadable',
            'summary': 'The uploaded file could not be analyzed as a readable image.',
            'penalty': 2,
        }
    finally:
        photo.seek(0)

    quality_flags = []
    if brightness < 45:
        quality_flags.append('too dark')
    elif brightness > 220:
        quality_flags.append('too bright')
    if contrast < 22:
        quality_flags.append('low contrast')
    if sharpness < 8:
        quality_flags.append('soft or blurry')

    if not quality_flags:
        return {
            'quality': 'good',
            'width': width,
            'height': height,
            'summary': f'Technical image quality is adequate ({width}x{height}, brightness and detail checks passed).',
            'penalty': 0,
        }

    penalty = 2 if len(quality_flags) >= 3 else 1
    return {
        'quality': 'limited',
        'width': width,
        'height': height,
        'summary': f'Technical image quality may limit visual assessment ({width}x{height}; {", ".join(quality_flags)}).',
        'penalty': penalty,
        'retake_required': sharpness < 8,
    }


def _present_rooster_estimate(record, number=1):
    """Present persisted results without rerunning models or rewriting history."""
    from .evaluation_status import tested_age_range
    from core.poultry_vision import assess_chicken_evidence, summarize_anatomy
    analysis = record.analysis or {}
    anatomy = analysis.get('anatomy') or {
        'status': 'unavailable', 'message': 'Anatomy was not analyzed for this saved estimate.',
        'legs': [], 'spurs': [], 'masks': [], 'measurements': [],
    }
    assessment = summarize_anatomy(anatomy)
    detection = analysis.get('chicken_detection') or {
        'status': 'unavailable', 'boxes': [], 'message': 'Chicken location was not analyzed for this saved estimate.',
    }
    quality = analysis.get('image_quality') or {}
    age_eligibility = analysis.get('age_eligibility') or {'status': 'unknown'}
    subject_check = verify_subject(detection, anatomy)
    prediction = analysis.get('age_prediction') if age_eligibility['status'] == 'supported' and subject_check['accepted'] else None
    if age_eligibility['status'] != 'supported' and (anatomy['spurs'] or anatomy['masks']):
        assessment['spur_detection_status'] = assessment['spur_detection_status'].replace('Spur detected', 'Spur candidate')
        assessment['spur_visibility'] = 'The model marked a candidate region. Its identity is unverified.'
    reference_prediction = prediction and prediction.get('method') == 'reference_matching'
    evaluation = (
        f"Historical checkpoint MAE: {prediction['test_mae_months']:.2f} months. "
        'Duplicate leakage was found; this is not independent validation or per-image confidence.'
        if prediction and not reference_prediction else 'No saved age-model evaluation is available.'
    )
    if reference_prediction:
        evaluation = 'Experimental reference matching. Independent accuracy has not been established.'
    elif prediction and prediction.get('model_variant') == 'finetuned':
        metrics = prediction.get('comparison_metrics') or {}
        evaluation = (
            f"Fine-tuned ResNet-18: validation MAE {metrics.get('validation_mae_months', 0):.2f} months; "
            f"held-out source-family MAE {prediction['test_mae_months']:.2f} months. "
            'The improvement is small; prior checkpoint training overlap means this is not independent validation on new chickens.'
        )
    subject = assess_chicken_evidence(detection, anatomy)
    blocked_age = not prediction and (subject_check['accepted'] and age_eligibility['status'] != 'supported'
                                      or age_eligibility['status'] in {'younger', 'older'})
    suppress_legacy_age = not prediction and bool(analysis.get('age_prediction') or record.estimated_age_range.startswith('Experimental estimate:'))
    reviewed = (analysis.get('spur_review') or {}).get('measurement')
    if reviewed:
        assessment['spur_length_assessment'] = (
            f"User-reviewed base-to-tip curve: {reviewed['length_px']:.1f} pixels"
            + (f"; {reviewed['physical_length_cm']:.2f} cm using your supplied scale."
               if reviewed.get('physical_length_cm') is not None else '. No calibrated centimeter value.')
        )
        assessment['spur_segmentation_status'] += ' A separate user-reviewed outline is available.'
    # Update display wording for historical results while preserving raw analysis.
    old_body_label = 'Possible chicken body; lower-score experimental candidate.'
    body_label = 'Chicken-body model prediction; lower-score experimental result.'
    return {
        'number': number, 'id': record.pk, 'photo_name': record.photo_name,
        'chicken_detected': subject['label'],
        'chicken_evidence': subject['explanation'],
        'chicken_location_assessment': detection['message'].replace(old_body_label, body_label),
        'chicken_detection_status': detection['status'], 'chicken_boxes': detection['boxes'],
        **assessment,
        'estimated_age_range': record.estimated_age_range if prediction else ('Age estimate unavailable' if blocked_age else 'Insufficient evidence'),
        'age_eligibility': age_eligibility,
        'age_generated': bool(prediction),
        'age_unavailable_message': AGE_UNAVAILABLE if age_eligibility['status'] != 'supported' else '',
        'subject_verification': subject_check,
        'tested_age_range': (tested_age_range(prediction) if prediction and not reference_prediction
                             else 'No calibrated age range is available.'),
        'reference_prediction': prediction if reference_prediction else None,
        'reference_age_message': analysis.get('reference_age_message', ''),
        'spur_observations': (AGE_UNAVAILABLE if blocked_age else subject_check['message']) if suppress_legacy_age else (
            record.spur_observations.replace(old_body_label, body_label) if subject_check['accepted'] else subject_check['message']
        ),
        'image_assessment': quality.get('summary', 'Image quality was not recorded.'),
        'photo_retake': analysis.get('photo_retake', ''),
        'reasoning': '' if suppress_legacy_age else record.reasoning,
        'confidence': record.confidence if prediction else 'Not available',
        'limitations': AGE_UNAVAILABLE if suppress_legacy_age else record.limitations,
        'model_evaluation': evaluation,
        'age_model': analysis.get('age_model', 'original'),
        'analysis_mode': analysis.get('analysis_mode', 'full'),
        'api_spur_assistance': anatomy.get('api_spur_assistance'),
        'reviewed_measurement': reviewed,
        'measurement_review_url': reverse('review_spur_measurement',args=[record.pk]),
        'photo_url': (reverse('rooster_estimate_photo', args=[record.pk])
                      if record.photo and quality.get('quality') != 'unreadable'
                      and record.photo.storage.exists(record.photo.name) else ''),
        'overlay': {
            'width': anatomy.get('image_width') or quality.get('width') or 0,
            'height': anatomy.get('image_height') or quality.get('height') or 0,
            'boxes': ([{**box, 'label': 'chicken', 'color': '#1976d2'} for box in detection['boxes']]
                      + [{**box, 'label': 'leg', 'color': '#e5a000'} for box in anatomy['legs']]
                      + [{**box, 'label': 'spur' if age_eligibility['status'] == 'supported' else 'spur candidate',
                          'color': '#d81b60'} for box in anatomy['spurs']]),
            'masks': anatomy['masks'], 'measurements': anatomy['measurements'],
            'reviewed_measurement': reviewed,
        },
    }


@login_required(login_url='login')
@bound_estimator_requests
def rooster_age_estimator_view(request):
    """Estimate chicken age from an uploaded spur image using the trained model."""
    # Opening the form or saved analysis must not load neural-network weights.
    # Real readiness is checked on submission, immediately before inference.
    age_model_ready = chicken_detector_ready = anatomy_ready = False
    from core.age_model_registry import candidate_entry
    candidate_available = candidate_entry() is not None
    selected_age_model = 'finetuned' if candidate_available else 'original'
    from core.age_reference_matching import UNAVAILABLE, configured_index, predict_reference_age
    reference_index = configured_index()
    use_reference_age = request.method == 'POST' and request.POST.get('use_reference_age') == 'on'
    from core.vision_api import is_configured
    spur_api_available = is_configured()
    from .models import SpurCacheConnection,SpurPredictionCache
    spur_api_available = spur_api_available or SpurCacheConnection.objects.filter(user=request.user).exists() or SpurPredictionCache.objects.filter(user=request.user).exists()
    results = []
    today = timezone.localdate()
    hatch_date_input = request.POST.get('hatch_date', '').strip()
    photo_date_input = request.POST.get('photo_date', '').strip()
    date_error = ''
    age_model_checked = False
    quick_mode = request.method == 'POST' and request.POST.get('analysis_mode') == 'age_only'

    if request.method == 'POST':
        from core.chicken_detection import detect_chicken, load_detector
        from core.poultry_vision import analyze_poultry, assess_chicken_evidence, constrain_legs_to_body, summarize_anatomy, vision_is_ready
        photos = request.FILES.getlist('photos')
        reanalysis_id = request.POST.get('reanalyze_estimate_id', '').strip()
        if reanalysis_id:
            if not is_record_id(reanalysis_id):
                raise Http404('Estimate not found.')
            original = get_object_or_404(RoosterAgeEstimate, pk=reanalysis_id, user=request.user)
            from django.core.files.uploadedfile import SimpleUploadedFile
            try:
                with original.photo.open('rb') as saved_photo:
                    photos = [SimpleUploadedFile(original.photo_name or 'saved-photo.jpg', saved_photo.read())]
            except (OSError, ValueError):
                photos = []
                messages.error(request, 'The saved photograph could not be opened for analysis.')
        calibration = None
        scale_text = request.POST.get('pixels_per_cm', '').strip()
        if scale_text:
            try:
                calibration = float(scale_text)
                if not math.isfinite(calibration) or calibration <= 0:
                    raise ValueError
                if len(photos) != 1:
                    calibration = None
                    messages.warning(request, 'A known scale applies to one photograph at a time. Pixel measurements will be shown for this batch.')
            except ValueError:
                calibration = None
                messages.warning(request, 'The scale must be a positive finite pixels-per-centimeter value. No centimeter measurement will be generated.')

        max_photos = settings.ROOSTER_ESTIMATOR_MAX_PHOTOS
        if len(photos) > max_photos:
            # Each photo runs several CPU models; an unbounded batch can exceed the
            # worker timeout and block every other user behind the inference slot.
            messages.error(request, f'Upload at most {max_photos} photos at a time. You selected {len(photos)}.')
            photos = []
        elif not photos:
            messages.error(request, 'Upload at least one image to continue.')

        age_eligibility = {'status': 'unknown'}
        if photos:
            try:
                age_eligibility = assess_age_range(hatch_date_input, photo_date_input, today)
                if age_eligibility.get('source') != 'photo' and len(photos) != 1:
                    raise ValueError('Upload one photo at a time when using hatch and photo dates.')
            except ValueError as error:
                date_error = str(error)
                photos = []
        if photos:
            chicken_detector_ready = load_detector() is not None
            if not quick_mode and age_eligibility['status'] != 'younger':
                anatomy_ready = vision_is_ready()
            if age_eligibility['status'] == 'supported':
                age_model_checked = True
                try:
                    from core.age_inference import model_is_ready, predict_rooster_age
                    age_model_ready = reference_index is not None if use_reference_age else model_is_ready(selected_age_model)
                except (ImportError, OSError, RuntimeError):
                    logger.exception('Age-estimation runtime could not be loaded')
                    messages.error(request, 'Age estimation is temporarily unavailable on this server. No age prediction will be generated until the model is available.')

        for index, photo in enumerate(photos):
            photo_name = photo.name
            photo_analysis = analyze_rooster_photo(photo)
            prediction = None
            original_prediction = None
            reference_age_message = UNAVAILABLE if use_reference_age and reference_index is None else ''
            from core.detection_refinement import refine_chicken, refine_anatomy
            detection = refine_chicken(photo, detect_chicken(photo), detect_chicken)
            anatomy = {'status':'not_run','legs':[],'spurs':[],'masks':[],'measurements':[],
                       'message':'Spur outlines and length measurements skipped in quick age mode.'}
            if age_eligibility['status'] == 'younger':
                anatomy['message'] = 'Spur analysis was skipped for a chick under one month old.'
            elif (not quick_mode or age_eligibility.get('source') == 'photo'
                  or not verify_subject(detection, anatomy)['accepted']):
                anatomy = analyze_poultry(photo, calibration, detection_only=True) if quick_mode else analyze_poultry(photo, calibration)
                anatomy = constrain_legs_to_body(detection, anatomy)
                anatomy = refine_anatomy(photo, detection, anatomy, analyze_poultry, calibration, detection_only=quick_mode)
                anatomy = constrain_legs_to_body(detection, anatomy)
                if request.POST.get('use_spur_api') == 'on' and spur_api_available:
                    from core.spur_api_assistance import assist_missed_spurs
                    anatomy = assist_missed_spurs(photo, anatomy, calibration,user=request.user)
            subject_check = verify_subject(detection, anatomy)
            assessment = summarize_anatomy(anatomy)
            needs_spur_detail = (
                (use_reference_age or age_eligibility.get('source') == 'photo')
                and subject_check['accepted']
                and not has_local_spur_evidence(anatomy)
            )
            photo_retake = ''
            if photo_analysis.get('retake_required'):
                photo_retake = 'This photo is too blurry or lacks detail for age estimation. Retake it in good light and focus on the leg and spur.'
            elif needs_spur_detail:
                photo_retake = SPUR_DETAIL_REQUIRED
            elif (subject_check['accepted'] and anatomy['status'] == 'completed'
                  and assessment['spur_visibility_value'] != 'clear'):
                photo_retake = 'The full spur could not be seen clearly. For a better view, retake the photo from the side with the spur base and tip in frame.'

            # Readability alone cannot establish that the photo depicts poultry.
            if (age_eligibility['status'] == 'supported' and subject_check['accepted']
                    and age_model_ready and photo_analysis['quality'] in {'good', 'limited'}
                    and not photo_analysis.get('retake_required') and not needs_spur_detail):
                try:
                    photo.seek(0)
                    if use_reference_age:
                        prediction, reference_age_message = predict_reference_age(photo, reference_index)
                    elif selected_age_model == 'finetuned':
                        prediction = predict_rooster_age(photo, model_variant='finetuned')
                    else:
                        prediction = predict_rooster_age(photo)
                except (OSError, ValueError, RuntimeError):
                    prediction = None
                if prediction and not 1 <= prediction['age_months'] <= 24:
                    prediction = None

            if prediction:
                age_months = prediction['age_months']
                age_range = f'Experimental estimate: {age_months:.1f} months'

                evidence = (
                    f'The ResNet-18 produced an experimental age estimate '
                    f'of {age_months:.1f} months from the uploaded pixels. '
                    'Anatomy model outputs, when available, are separate experimental predictions.'
                )

                reasoning = (
                    'The ResNet-18 model generated an age estimate by '
                    'comparing the uploaded image with patterns learned '
                    'from the labeled training images.'
                )

                confidence = 'Uncalibrated experimental estimate'

                limitations = (
                    'This is an estimate, not a confirmed age. The age model '
                    'does not detect chickens or spurs and does not measure '
                    'spur length itself. The separate anatomy models are experimental; detection scores '
                    'are not calibrated probabilities and predicted contours may be wrong. '
                    'Visible-mask pixel length is a projected estimate, not a verified anatomical measurement. '
                    'Image angle, lighting, and differences from '
                    'training images may affect this prediction. Dataset inspection found exact-duplicate '
                    'leakage in the historical split; performance on independent chickens is not established.'
                )
                if use_reference_age:
                    evidence = 'The estimated age is the median age of three similar verified-age spur reference photos.'
                    reasoning = 'The model compared visual features of the upload and the reference photos.'
                    confidence = 'Uncalibrated reference estimate'
                    limitations = 'Reference matching is experimental and its accuracy on unseen birds is not established.'
                if photo_analysis['quality'] == 'limited':
                    limitations = f"Image quality warning: {photo_analysis['summary']} {limitations}"

            else:
                age_range = 'Insufficient evidence'
                confidence = 'Not available'

                if photo_analysis['quality'] == 'unreadable':
                    evidence = (
                        'No age estimate was provided because the uploaded file '
                        'could not be decoded as an image.'
                    )
                    reasoning = (
                        'Upload a readable JPEG, PNG, or WebP photograph.'
                    )
                    limitations = (
                        f"{photo_analysis['summary']} Image quality alone "
                        'cannot confirm that the chicken or spur is visible.'
                    )
                    if photo_analysis.get('too_large'):
                        evidence='No age estimate was provided because this photo exceeds the free server image-size limit.'
                        reasoning=photo_analysis['summary']

                elif photo_analysis.get('retake_required') and age_eligibility['status'] == 'supported':
                    evidence = 'No age estimate was produced because the photo lacked clear detail.'
                    reasoning = photo_retake
                    limitations = photo_analysis['summary']
                elif age_eligibility['status'] in {'younger', 'older'} or (
                    subject_check['accepted'] and age_eligibility['status'] != 'supported'
                ):
                    age_range = 'Age estimate unavailable'
                    evidence = AGE_UNAVAILABLE
                    reasoning = 'The age model was skipped because the supported age range was not established.'
                    limitations = 'A body, leg or spur candidate alone cannot establish age.'
                elif not subject_check['accepted']:
                    evidence = subject_check['message']
                    reasoning = 'The age model was not run because subject verification did not pass.'
                    limitations = 'A leg candidate alone, weak detection or an unavailable detector does not authorize age estimation.'
                elif needs_spur_detail:
                    evidence = SPUR_DETAIL_REQUIRED
                    reasoning = 'The age model was skipped because the local spur detector could not verify the spur region.'
                    limitations = 'Body detection and API-only spur candidates do not provide sufficient evidence for a photo-only age estimate.'
                elif reference_age_message:
                    evidence = reference_age_message
                    reasoning = 'Reference matching did not return an estimate.'
                    limitations = 'Reference matching requires enough similar verified-age spur photos with consistent ages.'
                elif not age_model_ready:
                    evidence = 'The existing age model could not be loaded.'
                    reasoning = 'No age prediction was made.'
                    limitations = 'Check that the trained age-model file is present and valid.'
                else:
                    evidence = (
                        'The model could not generate a prediction '
                        'for this image.'
                    )
                    reasoning = 'The image prediction was unsuccessful.'
                    limitations = (
                        'Try uploading another clear, well-lit image.'
                    )

            record_data = {
                'user': request.user,
                'photo_name': photo_name,
                'chicken_detected': (
                    'yes' if detection['status'] == 'detected' else
                    'unassessed'
                ),
                'spur_visibility': assessment['spur_visibility_value'],
                'spur_length': 'unassessed',
                'spur_thickness': 'unassessed',
                'spur_point_shape': 'unassessed',
                'spur_curvature': 'unassessed',
                'secondary_clues': '',
                'estimated_age_range': age_range,
                'spur_observations': detection['message'] + ' ' + anatomy['message'] + ' ' + evidence,
                'reasoning': reasoning,
                'confidence': confidence,
                'limitations': limitations,
                'analysis': {
                    'workflow_version': 11,
                    'subject_verification': subject_check,
                    'age_eligibility': age_eligibility,
                    'inference_strategy': ('local_api_combined' if spur_api_available
                                           and request.POST.get('use_spur_api') == 'on' else 'local_only'),
                    'reanalysis_of': int(reanalysis_id) if reanalysis_id else None,
                    'chicken_assessment': assess_chicken_evidence(detection, anatomy),
                    'input_mode': 'experimental_image_estimate',
                    'image_quality': photo_analysis,
                    'photo_retake': photo_retake,
                    'reference_age_message': reference_age_message,
                    'chicken_detection': detection,
                    'anatomy': anatomy,
                    'api_spur_assistance': anatomy.get('api_spur_assistance'),
                    'anatomy_assessment': assessment,
                    'leg_detection': {'status': anatomy['status'], 'boxes': anatomy['legs']},
                    'spur_detection': {'status': anatomy['status'], 'boxes': anatomy['spurs']},
                    'spur_segmentation': {'status': anatomy['status'], 'masks': anatomy['masks']},
                    'spur_measurement': {'status': 'predicted_visible_length' if anatomy['measurements'] else 'unavailable',
                                         'measurements': anatomy['measurements'],
                                         'reason': 'Centimeter values require a supplied known in-plane scale; all geometry remains experimental.'},
                    'age_prediction': prediction,
                    'age_model': selected_age_model,
                    'supplied_pixels_per_cm': calibration,
                    'analysis_mode': 'age_only' if quick_mode else 'full',
                    'original_age_prediction': original_prediction,
                    'age_prediction_status': 'experimental' if prediction else 'not_produced',
                },
            }

            photo.seek(0)
            record_data['photo'] = photo

            record = RoosterAgeEstimate.objects.create(**record_data)

            results.append(_present_rooster_estimate(record, index+1))

        if results:
            successful = sum(result['age_generated'] for result in results)

            if successful:
                messages.success(request, f'Processed {len(results)} image(s). {successful} age estimate(s) generated.')

        if reanalysis_id and results:
            return redirect(reverse('rooster_age_estimator') + f"?estimate={results[-1]['id']}#latest-results")

    selected_estimate = request.GET.get('estimate', '').strip()
    if request.method == 'GET' and selected_estimate:
        if not is_record_id(selected_estimate):
            raise Http404('Estimate not found.')
        record = get_object_or_404(RoosterAgeEstimate, pk=selected_estimate, user=request.user)
        results = [_present_rooster_estimate(record)]
        selected_age_model = (record.analysis or {}).get('age_model', 'original')

    saved_estimates = Paginator(
        RoosterAgeEstimate.objects.filter(user=request.user).exclude(photo='').order_by('-created_at', '-pk'), 10,
    ).get_page(request.GET.get('page'))
    if saved_estimates:
        storage = saved_estimates[0].photo.storage
        names = [saved.photo.name for saved in saved_estimates]
        available_photos = (storage.existing_names(names) if hasattr(storage, 'existing_names')
                            else {name for name in names if storage.exists(name)})
    else:
        available_photos = set()

    for saved in saved_estimates:
        data = saved.analysis or {}
        saved.photo_available = saved.photo.name in available_photos and (data.get('image_quality') or {}).get('quality') != 'unreadable'
        checked = verify_subject(data.get('chicken_detection') or {}, data.get('anatomy') or {})
        saved.subject_verified = checked['accepted']
        saved.age_eligibility = data.get('age_eligibility') or {'status': 'unknown'}
        age_status = saved.age_eligibility['status']
        saved.age_generated = checked['accepted'] and age_status == 'supported' and bool(data.get('age_prediction'))
        age_blocked = age_status in {'younger', 'older'} or (checked['accepted'] and age_status != 'supported')
        saved.display_age = saved.estimated_age_range if saved.age_generated else ('Age estimate unavailable' if age_blocked else 'Insufficient evidence')
        saved.display_observations = (AGE_UNAVAILABLE if age_blocked else
                                      (data.get('photo_retake') or data.get('reference_age_message') or checked['message']))
        anatomy = data.get('anatomy') or {}
        saved.leg_detected = anatomy.get('status') == 'completed' and bool(anatomy.get('legs'))
        saved.spur_detected = anatomy.get('status') == 'completed' and bool(anatomy.get('spurs'))
        saved.spur_measured = anatomy.get('status') == 'completed' and bool(anatomy.get('measurements'))
        saved.measurement_partial = any(m.get('truncated_at_frame') for m in anatomy.get('measurements', []))
        saved.quick_analysis = data.get('analysis_mode') == 'age_only'

    return render(request, 'rooster_age_estimator.html', {
        'results': results,
        'today': today,
        'hatch_date_input': hatch_date_input,
        'photo_date_input': photo_date_input,
        'date_error': date_error,
        'saved_estimates': saved_estimates,
        'age_model_ready': age_model_ready,
        'age_model_checked': age_model_checked,
        'chicken_detector_ready': chicken_detector_ready,
        'anatomy_ready': anatomy_ready,
        'models_checked': request.method == 'POST',
        'candidate_available': candidate_available,
        'selected_age_model': selected_age_model,
        'reference_age_available': reference_index is not None,
        'use_reference_age': use_reference_age,
        'spur_api_available': spur_api_available,
        'viewing_saved': bool(request.method == 'GET' and selected_estimate),
        'max_photos': settings.ROOSTER_ESTIMATOR_MAX_PHOTOS,
    })


@login_required(login_url='login')
def rooster_estimate_photo(request, estimate_id):
    """Serve the owner's uploaded photograph even when DEBUG is disabled."""
    record = get_object_or_404(RoosterAgeEstimate, pk=estimate_id, user=request.user)
    if not record.photo:
        raise Http404('No photograph is attached to this estimate.')
    content_types = {'JPEG': 'image/jpeg', 'PNG': 'image/png', 'WEBP': 'image/webp'}
    try:
        with record.photo.open('rb') as source:
            with Image.open(source) as photo:
                content_type = content_types.get(photo.format)
                photo.verify()
        if content_type is None:
            raise Http404('Unsupported photograph format.')
        response = FileResponse(record.photo.open('rb'), content_type=content_type)
    except (OSError, ValueError, UnidentifiedImageError) as exc:
        raise Http404('The photograph is unavailable or unreadable.') from exc
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, no-store'
    return response


@login_required(login_url='login')
def reports_view(request):
    """Reports view."""
    from .evaluation_status import age_evaluation_status
    period = request.GET.get('period')
    if period not in {'daily', 'weekly', 'monthly', 'annual'}:
        period = None
    branches = Branch.objects.filter(farm__owner=request.user)
    today = timezone.localdate()
    branch = request.GET.get('branch')
    selected_branch = branches.filter(pk=branch).first() if is_record_id(branch) else None
    try:
        start = date.fromisoformat(request.GET.get('start', ''))
        end = min(date.fromisoformat(request.GET.get('end', '')), today)
        if end < start:
            raise ValueError
    except ValueError:
        start, end = today.replace(day=1), today
    return render(request, 'reports.html',{'branches':branches, 'selected_branch':selected_branch,
        'report_start':start, 'report_end':end,
        'age_evaluation_status':age_evaluation_status(), 'selected_period': period})


@login_required(login_url='login')
def production_records_view(request):
    """Filter and sort owned records before paginating available batches."""
    from production.models import ProductionRecord
    from revenue.models import Revenue
    from django.db.models import DecimalField, F, OuterRef, Subquery, Value
    from django.db.models.functions import Coalesce

    branches = Branch.objects.filter(farm__owner=request.user).order_by('name', 'pk')
    branch = request.GET.get('branch', '')
    product = request.GET.get('product', '')
    query = request.GET.get('q', '').strip()[:120]
    sort = request.GET.get('sort', 'newest')
    orderings = {
        'newest': ('-date', '-pk'), 'oldest': ('date', 'pk'),
        'available': ('-_available', '-date', '-pk'),
    }
    sold_by_batch = Revenue.objects.filter(production_id=OuterRef('pk')).order_by().values('production_id')
    sold_by_batch = sold_by_batch.annotate(total=Sum('quantity')).values('total')
    batches = (ProductionRecord.objects.select_related('flock', 'branch')
        .filter(user=request.user).exclude(flock__status='inactive').exclude(branch__status='inactive')
        .exclude(flock__branch__status='inactive')
        .annotate(_sold_quantity=Coalesce(Subquery(sold_by_batch), Value(0),
                                        output_field=DecimalField(max_digits=15, decimal_places=2)))
        .annotate(_available=F('quantity') - F('_sold_quantity')))
    if branch == 'unassigned':
        batches = batches.filter(branch__isnull=True)
    elif is_record_id(branch):
        batches = batches.filter(branch__in=branches.filter(pk=branch))
    else:
        branch = ''
    if product in dict(ProductionRecord.PRODUCT_TYPES):
        batches = batches.filter(product_type=product)
    else:
        product = ''
    if query:
        batches = batches.filter(Q(flock__flock_id__icontains=query) | Q(branch__name__icontains=query))
    if sort not in orderings:
        sort = 'newest'
    available = batches.filter(_available__gt=0)
    records = Paginator(available.order_by(*orderings[sort]), 10).get_page(request.GET.get('page'))
    totals = available.order_by().values('product_type', 'unit').annotate(
        produced=Sum('quantity'), sold=Sum('_sold_quantity'), available=Sum('_available'),
    ).order_by('product_type', 'unit')
    query_params = request.GET.copy()
    query_params.pop('page', None)
    return render(request, 'production_records.html', {
        'records': records, 'production_history': batches.filter(_available__lte=0),
        'branches': branches, 'selected_branch': branch, 'selected_product': product,
        'product_choices': ProductionRecord.PRODUCT_TYPES, 'query': query, 'sort': sort,
        'totals': totals, 'query_params': query_params.urlencode(),
    })


@login_required(login_url='login')
def production_record_create(request):
    """Create a production record."""
    form = ProductionRecordForm(request.POST or None, user=request.user)
    if request.method == 'POST' and form.is_valid():
        record = form.save(commit=False)
        record.user = request.user
        try:
            record.save()
        except ValidationError as error:
            form.add_error(None,error)
        else:
            create_activity_notification(
                request.user,
                f"Successfully added {record.get_product_type_display().lower()} production record",
                f"Recorded {record.quantity:g} {record.unit} for flock {record.flock.display_label} on {record.date}.",
                record,
            )
            messages.success(request, 'Production record added.')
            return redirect('production_records')
    return render(request, 'production_record_form.html', {
        'form': form,
        'title': 'Add Production Record',
        'submit_label': 'Save Record',
    })


@login_required(login_url='login')
def production_apply_birds(request,record_id):
    from production.models import ProductionRecord
    record=get_object_or_404(ProductionRecord.objects.select_related('flock','branch'),pk=record_id,user=request.user)
    error=None
    if request.method=='POST':
        if request.POST.get('confirmed')!='yes':
            error='Confirm that these chicken are still included in the live flock count.'
        else:
            try:count=record.apply_bird_transfer(request.user)
            except ValidationError as issue:error='; '.join(issue.messages)
            else:
                messages.success(request,f'{count} chicken transferred from the live flock. Zero-quantity flocks are in Flock History.' if count else 'This production entry has already been applied to the flock.')
                return redirect('production_records')
    return render(request,'production_apply_birds.html',{'record':record,'error':error})


@login_required(login_url='login')
def production_record_update(request, record_id):
    """Edit a production record."""
    from production.models import ProductionRecord
    record = get_object_or_404(ProductionRecord, pk=record_id, user=request.user)
    form = ProductionRecordForm(request.POST or None, instance=record, user=request.user)
    if request.method == 'POST' and form.is_valid():
        try:
            form.save()
        except ValidationError as error:
            form.add_error(None,error)
        else:
            messages.success(request, 'Production record updated.')
            return redirect('production_records')
    return render(request, 'production_record_form.html', {
        'form': form,
        'title': 'Edit Production Record',
        'submit_label': 'Update Record',
    })


@login_required(login_url='login')
def production_record_delete(request, record_id):
    """Delete a production record."""
    from production.models import ProductionRecord
    record = get_object_or_404(ProductionRecord, pk=record_id, user=request.user)
    if request.method == 'POST':
        if record.revenue_sales.exists():
            messages.error(request, 'This production entry has sales history and cannot be deleted.')
            return redirect('production_records')
        record.delete()
        messages.success(request, 'Production record deleted.')
    return redirect('production_records')


@login_required(login_url='login')
def mortality_records_view(request):
    """Mortality records page."""
    from production.models import MortalityRecord
    records = MortalityRecord.objects.select_related('flock', 'branch').filter(user=request.user).exclude(
        flock__status='inactive').exclude(branch__status='inactive').exclude(flock__branch__status='inactive').order_by(
        'branch__name', '-date', '-created_at', '-pk')
    records = Paginator(records, 10).get_page(request.GET.get('page'))
    return render(request, 'mortality_records.html', {'records': records})


@login_required(login_url='login')
def mortality_record_create(request):
    """Create a mortality record."""
    form = MortalityRecordForm(request.POST or None, user=request.user)
    if request.method == 'POST' and form.is_valid():
        record = form.save(commit=False)
        record.user = request.user
        try:
            record.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            record.flock.refresh_from_db()
            create_activity_notification(
                request.user,
                "Successfully added mortality record",
                (
                    f"Recorded {record.quantity} mortality for flock {record.flock.display_label} due to "
                    f"{record.get_reason_display().lower()}."
                ),
                record,
            )
            messages.success(request, f'Mortality record added. Flock {record.flock.display_label} was updated.')
            return redirect('mortality_records')
    return render(request, 'mortality_record_form.html', {
        'form': form,
        'title': 'Add Mortality Record',
        'submit_label': 'Save Record',
    })


@login_required(login_url='login')
def mortality_record_update(request, record_id):
    """Edit a mortality record."""
    from production.models import MortalityRecord
    record = get_object_or_404(MortalityRecord, pk=record_id, user=request.user)
    form = MortalityRecordForm(request.POST or None, instance=record, user=request.user)
    if request.method == 'POST' and form.is_valid():
        try:
            form.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, 'Mortality record updated.')
            return redirect('mortality_records')
    return render(request, 'mortality_record_form.html', {
        'form': form,
        'title': 'Edit Mortality Record',
        'submit_label': 'Update Record',
    })


@login_required(login_url='login')
def mortality_record_delete(request, record_id):
    """Delete a mortality record."""
    from production.models import MortalityRecord
    record = get_object_or_404(MortalityRecord, pk=record_id, user=request.user)
    if request.method == 'POST':
        record.delete()
        messages.success(request, 'Mortality record deleted.')
    return redirect('mortality_records')


@login_required(login_url='login')
def forecasting_view(request):
    """Forecast from each branch's own recorded revenue, costs and production."""
    from .branch_forecasting import forecast_context
    branches=list(Branch.objects.filter(farm__owner=request.user,status='active').order_by('name','pk'))
    selected=None
    branch_id=request.GET.get('branch','').strip()
    if branch_id:
        if not is_record_id(branch_id):raise Http404('Branch not found.')
        selected=next((branch for branch in branches if branch.pk==int(branch_id)),None)
        if selected is None:raise Http404('Branch not found.')
    ensure_month_end_forecast_notification(request.user)
    return render(request,'forecasting.html',forecast_context(request.user,branches,selected))


def ensure_month_end_forecast_notification(user):
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    if tomorrow.month == today.month:
        return

    month_marker = today.year * 100 + today.month
    notification_exists = user.notifications.filter(
        related_object_type='month_end_forecast',
        related_object_id=month_marker,
    ).exists()
    if notification_exists:
        return

    notification = create_activity_notification(
        user,
        "Month-end forecasting is ready",
        f"Review your month-end forecast for {today:%B %Y}, including projected revenue, profit, feed demand, and production.",
        notification_type='info',
    )
    if notification is None:  # In-app notifications are turned off.
        return
    notification.related_object_type = 'month_end_forecast'
    notification.related_object_id = month_marker
    notification.save(update_fields=['related_object_type', 'related_object_id'])


@login_required(login_url='login')
def scenario_analysis_view(request):
    """Scenario analysis page based on the logged-in user's encoded records."""
    from expenses.models import Expense
    from revenue.models import Revenue

    today = timezone.localdate()
    current_month_start = today.replace(day=1)

    def add_months(value, months):
        month_index = value.month - 1 + months
        year = value.year + month_index // 12
        month = month_index % 12 + 1
        return value.replace(year=year, month=month, day=1)

    def decimal_sum(queryset, field):
        return queryset.aggregate(total=Sum(field))['total'] or 0

    next_month_start = add_months(current_month_start, 1)
    current_revenue = Revenue.objects.filter(user=request.user, date__gte=current_month_start, date__lt=next_month_start)
    revenue = decimal_sum(
        current_revenue,
        'total_amount',
    )
    egg_revenue = decimal_sum(current_revenue.filter(revenue_type='eggs'), 'total_amount')
    expenses = decimal_sum(
        Expense.objects.filter(user=request.user, date__gte=current_month_start, date__lt=next_month_start),
        'amount',
    )
    feed_cost = decimal_sum(
        Expense.objects.filter(
            user=request.user,
            date__gte=current_month_start,
            date__lt=next_month_start,
        ).filter(Q(expense_type='feed') | Q(category='inventory') | Q(description__icontains='feed')),
        'amount',
    )
    profit = revenue - expenses

    month_starts = [add_months(current_month_start, offset) for offset in range(-5, 1)]
    monthly_profit = []
    for month_start in month_starts:
        next_month_start = add_months(month_start, 1)
        month_revenue = decimal_sum(
            Revenue.objects.filter(
                user=request.user,
                date__gte=month_start,
                date__lt=next_month_start,
            ),
            'total_amount',
        )
        month_expenses = decimal_sum(
            Expense.objects.filter(
                user=request.user,
                date__gte=month_start,
                date__lt=next_month_start,
            ),
            'amount',
        )
        monthly_profit.append({
            'label': month_start.strftime('%b %Y'),
            'is_partial': month_start == current_month_start,
            'revenue': float(month_revenue),
            'expenses': float(month_expenses),
            'profit': float(month_revenue - month_expenses),
        })

    recent_months = monthly_profit[-4:-1]
    predicted_revenue = sum(month['revenue'] for month in recent_months) / len(recent_months)
    predicted_expenses = sum(month['expenses'] for month in recent_months) / len(recent_months)
    predicted_profit = predicted_revenue - predicted_expenses
    next_month = add_months(current_month_start, 1)

    return render(request, 'scenario_analysis.html', {
        'scenario_metrics': {
            'revenue': revenue,
            'egg_revenue': egg_revenue,
            'expenses': expenses,
            'profit': profit,
            'feed_cost': feed_cost,
            'predicted_revenue': predicted_revenue,
            'predicted_expenses': predicted_expenses,
            'predicted_profit': predicted_profit,
            'prediction_month': next_month.strftime('%B %Y'),
            'prediction_source_months': [month['label'] for month in recent_months],
        },
        'monthly_profit': monthly_profit,
        'has_encoded_data': any([revenue, expenses]),
    })


@login_required(login_url='login')
def notifications_page(request):
    """User notifications page."""
    from notifications.models import Notification
    ensure_month_end_forecast_notification(request.user)
    notifications = Notification.objects.filter(user=request.user).order_by('-created_at', '-pk')
    page = Paginator(notifications, 10).get_page(request.GET.get('page'))
    return render(request, 'notifications_page.html', {'notifications': page})
