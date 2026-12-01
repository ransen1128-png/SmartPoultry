"""
Django settings for SMARTPOULTRY project.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent.parent
RUNNING_ON_RENDER = bool(os.getenv('RENDER') or os.getenv('RENDER_EXTERNAL_HOSTNAME'))

# Load project environment variables after BASE_DIR is known.
# Keep real environment variables from deployment platforms authoritative.
if not RUNNING_ON_RENDER:
    load_dotenv(BASE_DIR / '.env', override=False)

# SECURITY WARNING: keep the secret key used in production secret!
# The fallback is public (it is in source control): anyone could forge session
# cookies and password-reset tokens with it, so hosted deployments refuse it.
SECRET_KEY = os.getenv('SECRET_KEY', '').strip()
if not SECRET_KEY:
    if RUNNING_ON_RENDER:
        from django.core.exceptions import ImproperlyConfigured
        raise ImproperlyConfigured('SECRET_KEY must be set in the Render environment.')
    SECRET_KEY = 'django-insecure-dev-key-change-in-production'

RENDER_EXTERNAL_HOSTNAME = os.getenv('RENDER_EXTERNAL_HOSTNAME')

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG_ENV = os.getenv('DEBUG')
DEBUG = False if RUNNING_ON_RENDER else DEBUG_ENV.lower() in ('1', 'true', 'yes', 'on') if DEBUG_ENV is not None else True

ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1,.onrender.com').split(',')
    if host.strip()
]
if RENDER_EXTERNAL_HOSTNAME and RENDER_EXTERNAL_HOSTNAME not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.getenv('CSRF_TRUSTED_ORIGINS', 'https://*.onrender.com' if RUNNING_ON_RENDER else '').split(',')
    if origin.strip()
]

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'corsheaders',
    'core',
    'accounts',
    'flocks',
    'inventory',
    'revenue',
    'expenses',
    'analytics',
    'reports',
    'production',
    'notifications',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'core.middleware.PrivatePageCacheMiddleware',
    'core.middleware.UnreadableInputMiddleware',
    'core.middleware.FarmActivityMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

# HTTPS hardening for the hosted site. Render terminates TLS at its proxy and
# forwards the original scheme. Local runs stay on plain HTTP.
if RUNNING_ON_RENDER:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_SSL_REDIRECT = True
    # Render's internal health probe may not arrive over HTTPS.
    SECURE_REDIRECT_EXEMPT = [r'^__health/$']
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # Start HSTS short; raise to a year once HTTPS is confirmed stable.
    SECURE_HSTS_SECONDS = int(os.getenv('SECURE_HSTS_SECONDS', '3600'))
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = 'same-origin'

# The estimator runs several CPU models per photo behind one inference slot.
ROOSTER_ESTIMATOR_MAX_PHOTOS = int(os.getenv('ROOSTER_ESTIMATOR_MAX_PHOTOS', '5'))

ROOT_URLCONF = 'core.urls'
LOGIN_URL = 'login'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'smartpoultry' / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.admin_notifications.context',
            ],
        },
    },
]

WSGI_APPLICATION = 'core.wsgi.application'

# PostgreSQL is explicit locally and mandatory on Render.
from .database import database_settings
DATABASES = {'default': database_settings(os.environ, BASE_DIR)}

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'core.password_validation.PasswordComplexityValidator'},
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# Use HTTPS email delivery: Render's free plan blocks standard SMTP ports.
RESEND_API_KEY = os.getenv('RESEND_API_KEY', '').strip()
GMAIL_OAUTH_CLIENT_ID = os.getenv('GMAIL_CLIENT_ID', '').strip() or os.getenv('GMAIL_OAUTH_CLIENT_ID', '').strip()
GMAIL_OAUTH_CLIENT_SECRET = os.getenv('GMAIL_CLIENT_SECRET', '').strip() or os.getenv('GMAIL_OAUTH_CLIENT_SECRET', '').strip()
GMAIL_OAUTH_REFRESH_TOKEN = os.getenv('GMAIL_REFRESH_TOKEN', '').strip() or os.getenv('GMAIL_OAUTH_REFRESH_TOKEN', '').strip()
GMAIL_SENDER_EMAIL = os.getenv('GMAIL_SENDER_EMAIL', '').strip()
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', '').strip()
GMAIL_BACKEND = 'core.email_backend.GmailEmailBackend'
EMAIL_BACKEND = os.getenv('EMAIL_BACKEND', '').strip()
if not EMAIL_BACKEND:
    EMAIL_BACKEND = GMAIL_BACKEND if all((
        GMAIL_OAUTH_CLIENT_ID, GMAIL_OAUTH_CLIENT_SECRET, GMAIL_OAUTH_REFRESH_TOKEN,
        GMAIL_SENDER_EMAIL or DEFAULT_FROM_EMAIL,
    )) else 'core.email_backend.ResendEmailBackend'
if EMAIL_BACKEND == GMAIL_BACKEND and GMAIL_SENDER_EMAIL:
    DEFAULT_FROM_EMAIL = GMAIL_SENDER_EMAIL
EMAIL_HOST = os.getenv('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '587'))
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'true').lower() in ('true', '1', 'yes')
EMAIL_TIMEOUT = 10
PASSWORD_RESET_TIMEOUT = 30 * 60
PASSWORD_RESET_METHOD = os.getenv(
    'PASSWORD_RESET_METHOD', 'email' if RUNNING_ON_RENDER and EMAIL_BACKEND == GMAIL_BACKEND else 'questions',
).strip().lower()
# A canonical origin keeps reset links on this deployment, behind Render's proxy.
PASSWORD_RESET_BASE_URL = os.getenv(
    'PASSWORD_RESET_BASE_URL',
    f'https://{RENDER_EXTERNAL_HOSTNAME}' if RENDER_EXTERNAL_HOSTNAME else '',
).strip().rstrip('/')

# Internationalization
LANGUAGE_CODE = 'en-us'
# Farm dates are Philippine dates. With UTC, the site was a day behind from midnight to 8 AM.
TIME_ZONE = 'Asia/Manila'
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = '/static/'
FARM_MAP_TILE_URL = os.getenv('FARM_MAP_TILE_URL', 'https://tile.openstreetmap.org/{z}/{x}/{y}.png')
FARM_MAP_TILE_ATTRIBUTION = os.getenv('FARM_MAP_TILE_ATTRIBUTION', '© OpenStreetMap contributors')
FARM_MAP_TILE_ATTRIBUTION_URL = os.getenv('FARM_MAP_TILE_ATTRIBUTION_URL', 'https://www.openstreetmap.org/copyright')
GOOGLE_MAPS_EMBED_API_KEY = os.getenv('GOOGLE_MAPS_EMBED_API_KEY', '').strip()
GOOGLE_MAPS_BROWSER_API_KEY = os.getenv('GOOGLE_MAPS_BROWSER_API_KEY', '').strip()
GOOGLE_MAPS_GEOCODING_API_KEY = os.getenv('GOOGLE_MAPS_GEOCODING_API_KEY', '').strip()
FARM_GEOCODER_URL = os.getenv('FARM_GEOCODER_URL', '').strip()
FARM_PUBLIC_PLACE_LOOKUP = os.getenv('FARM_PUBLIC_PLACE_LOOKUP', 'true').strip().lower() in ('true', '1', 'yes')
FARM_GEOCODER_TOKEN = os.getenv('FARM_GEOCODER_TOKEN', '').strip()
FARM_GEOCODER_USER_AGENT = os.getenv('FARM_GEOCODER_USER_AGENT', 'SmartPoultry/1.0')
FARM_GEOCODER_ATTRIBUTION = os.getenv('FARM_GEOCODER_ATTRIBUTION', '')
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'smartpoultry' / 'static']
STORAGES = {
    # Uploads go to the database because Render's disk is cleared on every deploy.
    'default': {'BACKEND': 'core.storage.DatabaseStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
WHITENOISE_USE_FINDERS = True

# Media files
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Custom User Model
AUTH_USER_MODEL = 'accounts.UserProfile'

# REST Framework Configuration
REST_FRAMEWORK = {
    'EXCEPTION_HANDLER': 'core.api_errors.api_exception_handler',
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
}

# CORS Configuration
CORS_ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:8000",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:8000",
]
