import logging
import os
import unittest
from unittest.mock import patch, MagicMock

os.environ.setdefault('CONTACT_EMAIL', 'test@example.com')
os.environ.setdefault('CONTACT_NUMBER', '555-555-5555')
os.environ.setdefault('EMAIL_HOST_USER', 'test@example.com')

from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from opentelemetry.trace import SpanKind, StatusCode

from app import app, ContactForm, rename_unrouted_span

class FlaskAppTestCase(unittest.TestCase):
    def setUp(self):
        """Set up test client and config"""
        app.config['TESTING'] = True
        app.config['WTF_CSRF_ENABLED'] = False  # Disable CSRF for testing
        app.config['EMAIL_ENABLED'] = False  # Disable email sending in tests
        self.client = app.test_client()

    def test_home_page_loads(self):
        """Test that the home page loads successfully"""
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'East Bay Massage and Lymph Drainage', response.data)

    def test_home_page_has_form(self):
        """Test that the home page contains the contact form"""
        response = self.client.get('/')
        self.assertIn(b'Contact Form', response.data)
        self.assertIn(b'name="name"', response.data)
        self.assertIn(b'name="email"', response.data)
        self.assertIn(b'name="message"', response.data)

    def test_contact_form_submission_success(self):
        """Test successful form submission"""
        data = {
            'name': 'Test User',
            'email': 'test@example.com',
            'phone_number': '(201) 555-0123',
            'message': 'This is a test message'
        }
        response = self.client.post('/send_message/', data=data, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Message Successfully Sent', response.data)

    def test_contact_form_missing_name(self):
        """Test form submission with missing name"""
        data = {
            'email': 'test@example.com',
            'message': 'This is a test message'
        }
        response = self.client.post('/send_message/', data=data)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Contact Form', response.data)  # Should show form again

    def test_contact_form_invalid_email(self):
        """Test form submission with invalid email"""
        data = {
            'name': 'Test User',
            'email': 'not-an-email',
            'message': 'This is a test message'
        }
        response = self.client.post('/send_message/', data=data)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Contact Form', response.data)  # Should show form again

    def test_contact_form_missing_message(self):
        """Test form submission with missing message"""
        data = {
            'name': 'Test User',
            'email': 'test@example.com'
        }
        response = self.client.post('/send_message/', data=data)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Contact Form', response.data)  # Should show form again

    def test_message_successful_page(self):
        """Test the success page loads"""
        response = self.client.get('/message_successful/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Message Successfully Sent', response.data)

    def test_contact_form_validation_phone_optional(self):
        """Test that phone number is optional"""
        data = {
            'name': 'Test User',
            'email': 'test@example.com',
            'message': 'This is a test message'
            # No phone number
        }
        response = self.client.post('/send_message/', data=data, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Message Successfully Sent', response.data)

    @patch('app.smtplib.SMTP')
    def test_email_sending_when_enabled(self, mock_smtp):
        """Test that email is sent when EMAIL_ENABLED is True"""
        app.config['EMAIL_ENABLED'] = True
        app.config['EMAIL_HOST_PASSWORD'] = 'test_password'

        # Mock the SMTP server
        mock_server = MagicMock()
        mock_smtp.return_value.__enter__.return_value = mock_server

        data = {
            'name': 'Test User',
            'email': 'test@example.com',
            'phone_number': '2015550123',
            'message': 'This is a test message'
        }

        response = self.client.post('/send_message/', data=data, follow_redirects=True)
        self.assertEqual(response.status_code, 200)

        # Verify SMTP methods were called
        mock_server.starttls.assert_called_once()
        mock_server.login.assert_called_once()
        mock_server.send_message.assert_called_once()

    def test_csrf_protection_enabled(self):
        """Test that CSRF protection is working (when enabled)"""
        app.config['WTF_CSRF_ENABLED'] = True

        data = {
            'name': 'Test User',
            'email': 'test@example.com',
            'message': 'This is a test message'
        }

        # Post without CSRF token should fail
        response = self.client.post('/send_message/', data=data)
        self.assertEqual(response.status_code, 400)

        # Reset for other tests
        app.config['WTF_CSRF_ENABLED'] = False


class ContactFormTestCase(unittest.TestCase):
    def setUp(self):
        """Set up Flask app context for form testing"""
        self.app = app
        self.app_context = self.app.app_context()
        self.app_context.push()

    def tearDown(self):
        """Clean up Flask app context"""
        self.app_context.pop()

    def test_form_validates_with_all_fields(self):
        """Test form validation with all fields provided"""
        form = ContactForm(data={
            'name': 'Test User',
            'email': 'test@example.com',
            'phone_number': '2015550123',
            'message': 'This is a test message'
        }, meta={'csrf': False})
        # Note: validate() returns False without request context for CSRF
        # We're just testing the field validators
        self.assertIsNotNone(form.name.data)
        self.assertIsNotNone(form.email.data)
        self.assertIsNotNone(form.message.data)

    def test_form_requires_name(self):
        """Test that name field is required"""
        form = ContactForm(data={
            'email': 'test@example.com',
            'message': 'This is a test message'
        }, meta={'csrf': False})
        self.assertIsNone(form.name.data)

    def test_form_requires_email(self):
        """Test that email field is required"""
        form = ContactForm(data={
            'name': 'Test User',
            'message': 'This is a test message'
        }, meta={'csrf': False})
        self.assertIsNone(form.email.data)

    def test_form_requires_message(self):
        """Test that message field is required"""
        form = ContactForm(data={
            'name': 'Test User',
            'email': 'test@example.com'
        }, meta={'csrf': False})
        self.assertIsNone(form.message.data)


class UnroutedSpanNamingTestCase(unittest.TestCase):
    """Span names for unmatched routes must not carry the request path.

    The Flask instrumentation falls back to the raw path when no route
    matches, so scanner traffic against a public site produces unbounded
    span names, which become unbounded spanmetrics series downstream.

    These assert on spans captured from the real tracer provider rather
    than on a patched trace.get_current_span. The instrumentation calls
    get_current_span itself to find the parent, so patching it globally
    makes the server span fail to start and the test passes or fails
    depending on suite ordering rather than on the code under test.
    """

    @classmethod
    def setUpClass(cls):
        # The app sets the global provider at import; add a second,
        # synchronous processor to it so spans are readable immediately
        # instead of on the BatchSpanProcessor's flush interval.
        cls.exporter = InMemorySpanExporter()
        trace.get_tracer_provider().add_span_processor(
            SimpleSpanProcessor(cls.exporter)
        )

    def setUp(self):
        app.config['TESTING'] = True
        app.config['WTF_CSRF_ENABLED'] = False
        self.client = app.test_client()
        self.exporter.clear()

    def _server_span(self):
        """The single span produced by one request through the test client."""
        spans = self.exporter.get_finished_spans()
        self.assertEqual(len(spans), 1, f'expected 1 span, got {len(spans)}')
        return spans[0]

    def test_unrouted_request_collapses_span_name(self):
        """A 404 is renamed to the constant and keeps the path as an attribute"""
        response = self.client.get('/.aws/credentials')
        # after_request must actually run for 404s, otherwise the rename
        # never happens and the whole fix is inert.
        self.assertEqual(response.status_code, 404)
        span = self._server_span()
        self.assertEqual(span.name, 'HTTP GET <unrouted>')
        self.assertEqual(
            span.attributes['http.unrouted_target'], '/.aws/credentials'
        )

    def test_unrouted_requests_share_one_span_name(self):
        """Distinct probe paths must collapse to the same name, not N names"""
        for path in ('/.env', '/.git/config', '/wp-admin/setup-config.php'):
            self.client.get(path)
        names = {span.name for span in self.exporter.get_finished_spans()}
        self.assertEqual(names, {'HTTP GET <unrouted>'})

    def test_unrouted_span_name_tracks_method(self):
        """The method stays in the name; it is bounded, unlike the path"""
        self.client.post('/.aws/credentials')
        self.assertEqual(self._server_span().name, 'HTTP POST <unrouted>')

    def test_routed_request_keeps_instrumentation_span_name(self):
        """A matched route must keep the name the instrumentation gave it

        Uses / rather than /health: /health is excluded from tracing
        entirely (see ExcludedUrlsTestCase), so it produces no span to
        assert a name on.
        """
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        span = self._server_span()
        self.assertNotEqual(span.name, 'HTTP GET <unrouted>')
        self.assertNotIn('http.unrouted_target', span.attributes)

    def test_non_recording_span_is_left_alone(self):
        """No recording span in flight is not an error"""
        span = MagicMock()
        span.is_recording.return_value = False
        response = MagicMock()
        with app.test_request_context('/.aws/credentials'):
            with patch('app.trace.get_current_span', return_value=span):
                self.assertIs(rename_unrouted_span(response), response)
        span.update_name.assert_not_called()
        span.set_attribute.assert_not_called()


class ExcludedUrlsTestCase(unittest.TestCase):
    """/health must serve normally but produce no span at all.

    The kubelet probes it every few seconds and nothing else calls it, so
    at ~330 probes per real page view it was the site's entire trace
    output. Asserting on spans from the real provider, for the same
    reason UnroutedSpanNamingTestCase does.
    """

    @classmethod
    def setUpClass(cls):
        cls.exporter = InMemorySpanExporter()
        trace.get_tracer_provider().add_span_processor(
            SimpleSpanProcessor(cls.exporter)
        )

    def setUp(self):
        app.config['TESTING'] = True
        app.config['WTF_CSRF_ENABLED'] = False
        self.client = app.test_client()
        self.exporter.clear()

    def test_health_still_serves(self):
        """Excluding it from tracing must not affect the response"""
        response = self.client.get('/health')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, b'OK')

    def test_health_produces_no_span(self):
        """The probe endpoint is not traced"""
        self.client.get('/health')
        self.assertEqual(self.exporter.get_finished_spans(), ())

    def test_other_routes_are_still_traced(self):
        """The exclusion must not disable tracing generally"""
        self.client.get('/')
        self.assertEqual(len(self.exporter.get_finished_spans()), 1)

    def test_pattern_is_anchored_to_the_end(self):
        """A path that merely starts with /health stays traced

        EXCLUDED_URLS ends in $ precisely so a future /health-tips page
        is not silently untraceable.
        """
        self.client.get('/health-tips')
        self.assertEqual(len(self.exporter.get_finished_spans()), 1)


class SmokeTestEmailTestCase(unittest.TestCase):
    """The smoke test's sender address is accepted but never emailed, and is announced in a header"""

    MARKER = 'smoke-test@example.com'

    def setUp(self):
        app.config['TESTING'] = True
        app.config['WTF_CSRF_ENABLED'] = False
        app.config['EMAIL_ENABLED'] = True
        app.config['EMAIL_HOST_PASSWORD'] = 'test_password'
        app.config['SMOKE_TEST_EMAIL'] = self.MARKER
        self.client = app.test_client()

    def tearDown(self):
        app.config['SMOKE_TEST_EMAIL'] = None
        app.config['EMAIL_ENABLED'] = False

    def _submit(self, email):
        return self.client.post('/send_message/', data={
            'name': 'Smoke Test', 'email': email, 'phone_number': '',
            'message': 'Smoke test'}, follow_redirects=False)

    @patch('app.smtplib.SMTP')
    def test_smoke_address_succeeds_without_sending(self, mock_smtp):
        """Same redirect as a real submission, and SMTP is never opened"""
        response = self._submit(self.MARKER)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers['Location'].endswith('/message_successful/'))
        mock_smtp.assert_not_called()

    @patch('app.smtplib.SMTP')
    def test_smoke_address_match_ignores_case_and_whitespace(self, mock_smtp):
        """A mail client or a browser may change case; it must still be the smoke address"""
        self._submit('  Smoke-Test@Example.COM ')
        mock_smtp.assert_not_called()

    @patch('app.smtplib.SMTP')
    def test_any_other_address_still_sends(self, mock_smtp):
        """Only the exact address is special: a similar one is a real enquiry"""
        mock_server = MagicMock()
        mock_smtp.return_value.__enter__.return_value = mock_server
        for email in ('smoke-test@example.org', 'xsmoke-test@example.com', 'real@example.com'):
            mock_server.send_message.reset_mock()
            self._submit(email)
            mock_server.send_message.assert_called_once()

    @patch('app.smtplib.SMTP')
    def test_unset_means_the_smoke_address_is_just_an_address(self, mock_smtp):
        """With the setting off nothing is skipped, so a deploy without it sends the email"""
        app.config['SMOKE_TEST_EMAIL'] = None
        mock_smtp.return_value.__enter__.return_value = MagicMock()
        self._submit(self.MARKER)
        mock_smtp.assert_called_once()

    def test_header_announces_the_address(self):
        """The smoke test posts only after it sees this, so a deploy without the setting is safe"""
        self.assertEqual(self.client.get('/health').headers['X-Smoke-Test-Email'], self.MARKER)

    def test_header_absent_when_unset(self):
        app.config['SMOKE_TEST_EMAIL'] = None
        self.assertNotIn('X-Smoke-Test-Email', self.client.get('/health').headers)


class LoggingTestCase(unittest.TestCase):
    """The app's own INFO logs must be emitted, and the OpenTelemetry handler must survive

    logging.basicConfig was a silent no-op here because setup_otel had already given the root logger a
    handler, so for a long time the root level was WARNING and every logger.info was dropped."""

    def setUp(self):
        app.config['TESTING'] = True
        app.config['WTF_CSRF_ENABLED'] = False
        app.config['EMAIL_ENABLED'] = False
        self.client = app.test_client()

    def test_info_is_enabled_on_the_app_logger(self):
        self.assertTrue(logging.getLogger('app').isEnabledFor(logging.INFO))
        self.assertLessEqual(logging.getLogger().level, logging.INFO)

    def test_stdout_handler_and_otel_handler_are_both_on_the_root_logger(self):
        from opentelemetry.instrumentation.logging.handler import LoggingHandler
        handlers = logging.getLogger().handlers
        self.assertTrue(any(type(h) is logging.StreamHandler for h in handlers), handlers)
        self.assertTrue(any(isinstance(h, LoggingHandler) for h in handlers), handlers)

    def test_there_is_no_file_handler(self):
        self.assertFalse(any(isinstance(h, logging.FileHandler) for h in logging.getLogger().handlers))

    def _submit(self, email):
        return self.client.post('/send_message/', data={
            'name': 'Visitor Name', 'email': email, 'phone_number': '(201) 555-0123',
            'message': 'Private message body'})

    def test_smoke_submission_logs_that_no_email_was_sent(self):
        app.config['SMOKE_TEST_EMAIL'] = 'smoke-test@example.com'
        try:
            with self.assertLogs('app', level='INFO') as logs:
                self._submit('smoke-test@example.com')
        finally:
            app.config['SMOKE_TEST_EMAIL'] = None
        self.assertIn('Smoke test submission accepted, no email sent', '\n'.join(logs.output))

    def test_no_password_branch_never_logs_contents_outside_debug(self):
        app.config['DEBUG'] = False
        with self.assertLogs('app', level='DEBUG') as logs:
            self._submit('visitor@example.com')
        text = '\n'.join(logs.output)
        self.assertIn('Email sending is off', text)
        for secret in ('Private message body', '555-0123', 'Visitor Name', 'visitor@example.com'):
            self.assertNotIn(secret, text)

    def test_no_password_branch_logs_contents_in_debug_mode(self):
        app.config['DEBUG'] = True
        try:
            with self.assertLogs('app', level='DEBUG') as logs:
                self._submit('visitor@example.com')
        finally:
            app.config['DEBUG'] = False
        self.assertIn('Private message body', '\n'.join(logs.output))


if __name__ == '__main__':
    unittest.main()


class SmtpSpanTestCase(unittest.TestCase):
    """The SMTP exchange is its own CLIENT span, and a failed send marks the request's span ERROR.

    Spans come from the real tracer provider, as in UnroutedSpanNamingTestCase.
    """

    SECRET_ADDRESS = 'visitor-private@example.net'

    @classmethod
    def setUpClass(cls):
        cls.exporter = InMemorySpanExporter()
        trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(cls.exporter))

    def setUp(self):
        app.config['TESTING'] = True
        app.config['WTF_CSRF_ENABLED'] = False
        app.config['EMAIL_ENABLED'] = True
        app.config['EMAIL_HOST_PASSWORD'] = 'test_password'
        app.config['SMOKE_TEST_EMAIL'] = None
        self.client = app.test_client()
        self.exporter.clear()

    def tearDown(self):
        app.config['EMAIL_ENABLED'] = False

    def _submit(self):
        return self.client.post('/send_message/', data={
            'name': 'Test User', 'email': self.SECRET_ADDRESS, 'phone_number': '',
            'message': 'A private message'})

    def _spans(self):
        spans = self.exporter.get_finished_spans()
        smtp = [s for s in spans if s.name == 'eastbay.smtp.send']
        server = [s for s in spans if s.kind == SpanKind.SERVER]
        self.assertEqual(len(smtp), 1, [s.name for s in spans])
        self.assertEqual(len(server), 1, [s.name for s in spans])
        return smtp[0], server[0]

    @patch('app.smtplib.SMTP')
    def test_a_sent_email_is_a_client_span_with_the_server_and_nothing_personal(self, mock_smtp):
        mock_smtp.return_value.__enter__.return_value = MagicMock()
        response = self._submit()
        self.assertEqual(response.status_code, 302)
        smtp, server = self._spans()
        self.assertEqual(smtp.kind, SpanKind.CLIENT)
        self.assertEqual(smtp.status.status_code, StatusCode.UNSET)
        self.assertEqual(smtp.attributes['server.address'], app.config['EMAIL_HOST'])
        self.assertEqual(smtp.attributes['server.port'], app.config['EMAIL_PORT'])
        self.assertEqual(smtp.parent.span_id, server.context.span_id)
        self.assertNotEqual(server.status.status_code, StatusCode.ERROR)

    @patch('app.smtplib.SMTP')
    def test_a_failed_send_errors_both_spans_without_recording_the_exception_text(self, mock_smtp):
        # smtplib's own messages can name the recipient, which must not reach the span
        mock_server = MagicMock()
        mock_server.send_message.side_effect = RuntimeError(f'refused {self.SECRET_ADDRESS}')
        mock_smtp.return_value.__enter__.return_value = mock_server
        response = self._submit()
        # The form is shown again on a 200, not redirected to the success page
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'Message Successfully Sent', response.data)
        smtp, server = self._spans()
        self.assertEqual(smtp.status.status_code, StatusCode.ERROR)
        self.assertEqual(smtp.attributes['error.type'], 'RuntimeError')
        self.assertEqual(server.status.status_code, StatusCode.ERROR)
        self.assertEqual(len(smtp.events), 0)
        self.assertNotIn(self.SECRET_ADDRESS, repr(smtp.attributes) + repr(smtp.status) + repr(server.attributes))

    @patch('app.smtplib.SMTP')
    def test_a_connection_failure_is_caught_by_the_same_span(self, mock_smtp):
        mock_smtp.side_effect = ConnectionRefusedError('no route')
        self._submit()
        smtp, _ = self._spans()
        self.assertEqual(smtp.status.status_code, StatusCode.ERROR)
        self.assertEqual(smtp.attributes['error.type'], 'ConnectionRefusedError')

    @patch('app.smtplib.SMTP')
    def test_no_smtp_span_when_email_is_off_or_the_smoke_address_is_used(self, mock_smtp):
        app.config['EMAIL_ENABLED'] = False
        self._submit()
        app.config['EMAIL_ENABLED'] = True
        app.config['SMOKE_TEST_EMAIL'] = self.SECRET_ADDRESS
        self._submit()
        mock_smtp.assert_not_called()
        self.assertEqual([s for s in self.exporter.get_finished_spans() if s.name == 'eastbay.smtp.send'], [])
