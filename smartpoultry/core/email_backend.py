"""Transactional email over HTTPS, including on Render's free web services."""
from base64 import urlsafe_b64encode
import json
import logging
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend
from django.core.exceptions import ImproperlyConfigured


logger = logging.getLogger(__name__)
GOOGLE_TOKEN_URL = 'https://oauth2.googleapis.com/token'
GMAIL_SEND_URL = 'https://gmail.googleapis.com/gmail/v1/users/me/messages/send'


class EmailDeliveryError(Exception):
    """A sanitized error: never include API keys, recipients or reset links."""


class GmailAuthorizationError(EmailDeliveryError):
    """Gmail explicitly rejected the current access token."""


class ResendEmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages or []:
            if not message.recipients():
                continue
            try:
                if not settings.RESEND_API_KEY or not message.from_email:
                    raise ImproperlyConfigured('Email API key and verified sender are required.')
                payload = {
                    'from': message.from_email,
                    'to': list(message.to),
                    'subject': message.subject,
                    'text': message.body,
                }
                for field in ('cc', 'bcc', 'reply_to'):
                    if getattr(message, field):
                        payload[field] = list(getattr(message, field))
                for content, mimetype in getattr(message, 'alternatives', []):
                    if mimetype == 'text/html':
                        payload['html'] = content
                request = Request(
                    'https://api.resend.com/emails',
                    data=json.dumps(payload).encode('utf-8'),
                    headers={
                        'Authorization': 'Bearer ' + settings.RESEND_API_KEY,
                        'Content-Type': 'application/json',
                        'User-Agent': 'SmartPoultry/1.0',
                    },
                    method='POST',
                )
                try:
                    with urlopen(request, timeout=settings.EMAIL_TIMEOUT) as response:
                        result = json.loads(response.read(65536))
                        if not isinstance(result, dict) or not result.get('id'):
                            raise EmailDeliveryError('Email service did not confirm acceptance.')
                except HTTPError as error:
                    raise EmailDeliveryError(f'Email service returned HTTP {error.code}.') from None
                except (URLError, OSError, ValueError) as error:
                    raise EmailDeliveryError('Email service could not be reached or returned an invalid response.') from None
                sent += 1
            except (EmailDeliveryError, ImproperlyConfigured):
                if not self.fail_silently:
                    raise
        return sent


class GmailEmailBackend(BaseEmailBackend):
    """Send as the Gmail mailbox that granted the send-only OAuth scope."""

    @staticmethod
    def _post(url, data, headers):
        request = Request(url, data=data, headers=headers, method='POST')
        try:
            with urlopen(request, timeout=settings.EMAIL_TIMEOUT) as response:
                result = json.loads(response.read(65536))
        except HTTPError as error:
            with error:
                if url == GOOGLE_TOKEN_URL and error.code == 400:
                    try:
                        details = json.loads(error.read(65536))
                    except (OSError, ValueError):
                        details = None
                    if isinstance(details, dict) and details.get('error') == 'invalid_grant':
                        raise EmailDeliveryError('Gmail refresh token is invalid or expired. Reauthorize the sender.') from None
                if url == GMAIL_SEND_URL and error.code == 401:
                    raise GmailAuthorizationError('Gmail rejected the access token.') from None
                operation = 'OAuth token refresh' if url == GOOGLE_TOKEN_URL else 'message send'
                raise EmailDeliveryError(f'Gmail {operation} returned HTTP {error.code}.') from None
        except (URLError, OSError, ValueError):
            raise EmailDeliveryError('Google email service could not be reached or returned an invalid response.') from None
        if not isinstance(result, dict):
            raise EmailDeliveryError('Google email service returned an invalid response.')
        return result

    def _access_token(self):
        credentials = {
            'client_id': settings.GMAIL_OAUTH_CLIENT_ID,
            'client_secret': settings.GMAIL_OAUTH_CLIENT_SECRET,
            'refresh_token': settings.GMAIL_OAUTH_REFRESH_TOKEN,
        }
        if not all(credentials.values()):
            raise ImproperlyConfigured('Gmail OAuth credentials are required.')
        result = self._post(
            GOOGLE_TOKEN_URL,
            urlencode({**credentials, 'grant_type': 'refresh_token'}).encode('utf-8'),
            {'Content-Type': 'application/x-www-form-urlencoded'},
        )
        token = result.get('access_token')
        if not isinstance(token, str) or not token:
            raise EmailDeliveryError('Google did not return an email access token.')
        return token

    def _send(self, token, raw):
        return self._post(
            GMAIL_SEND_URL,
            json.dumps({'raw': raw}).encode('utf-8'),
            {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'},
        )

    def send_messages(self, email_messages):
        sent = 0
        token = None
        for message in email_messages or []:
            if not message.recipients():
                continue
            try:
                if not settings.DEFAULT_FROM_EMAIL or message.from_email != settings.DEFAULT_FROM_EMAIL:
                    raise ImproperlyConfigured('Use the configured Gmail sender address.')
                if token is None:
                    token = self._access_token()
                mime = message.message()
                if message.bcc:
                    mime['Bcc'] = ', '.join(message.bcc)
                raw = urlsafe_b64encode(mime.as_bytes()).decode('ascii')
                try:
                    result = self._send(token, raw)
                except GmailAuthorizationError:
                    token = self._access_token()
                    result = self._send(token, raw)
                if not result.get('id'):
                    raise EmailDeliveryError('Gmail did not confirm acceptance.')
                sent += 1
            except (EmailDeliveryError, ImproperlyConfigured) as error:
                # These errors contain fixed text and HTTP status codes only.
                logger.warning('Gmail delivery failed: %s', error)
                if not self.fail_silently:
                    raise
        return sent
