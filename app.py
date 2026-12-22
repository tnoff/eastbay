import os
import logging
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for
from flask_wtf import FlaskForm, CSRFProtect
from wtforms import StringField, TextAreaField
from wtforms.validators import DataRequired, Email, Length, ValidationError
import phonenumbers
from email.mime.text import MIMEText
import smtplib

# OpenTelemetry imports
from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry._logs import set_logger_provider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.instrumentation.flask import FlaskInstrumentor

# Setup OpenTelemetry
# Requests that are not worth a trace, as a comma-separated list of regexes
# matched (re.search) against the full request URL.
#
# /health is hit by the kubelet's readiness and liveness probes and by nothing
# else. Measured 2026-08-22: 0.28 spans/s, which was 3% of everything reaching
# Tempo cluster-wide, against real user traffic on this site of 0.0008 spans/s
# — roughly 330 probes for every genuine page view. Every one landed as its own
# single-span trace nobody will ever open.
#
# Anchored with $ so it cannot swallow a real route that merely contains the
# word (a future /health-tips page stays traced).
EXCLUDED_URLS = '/health$'

def setup_otel(app):
    trace.set_tracer_provider(TracerProvider())
    span_processor = BatchSpanProcessor(OTLPSpanExporter())
    trace.get_tracer_provider().add_span_processor(span_processor)
    FlaskInstrumentor().instrument_app(app, excluded_urls=EXCLUDED_URLS)

    logger_provider = LoggerProvider()
    set_logger_provider(logger_provider)
    log_exporter = OTLPLogExporter()
    logger_provider.add_log_record_processor(BatchLogRecordProcessor(log_exporter))
    handler = LoggingHandler(level=logging.INFO, logger_provider=logger_provider)
    logging.getLogger().addHandler(handler)

# Configuration
class Config:
    # Secret key for CSRF protection. SECRET_KEY_FILE is a path, not a
    # credential -- the actual value is read from FLASK_SECRET_KEY or that
    # file below, never hardcoded here.
    SECRET_KEY_FILE = 'secret_key'  # nosec B105
    SECRET_KEY = os.environ.get('FLASK_SECRET_KEY', None)

    if SECRET_KEY is None:
        if os.path.exists(SECRET_KEY_FILE):
            with open(SECRET_KEY_FILE, 'r') as f:
                SECRET_KEY = f.read().strip()
        else:
            raise Exception('No secret key found. Set FLASK_SECRET_KEY env var or create secret_key file')

    # Debug mode
    DEBUG = False
    FORCE_DEBUG = os.environ.get('FORCE_DEBUG', False)
    if os.path.exists(SECRET_KEY_FILE) or FORCE_DEBUG:
        DEBUG = True

    # Contact info
    CONTACT_EMAIL = os.environ.get('CONTACT_EMAIL')
    if CONTACT_EMAIL is None:
        raise Exception('CONTACT_EMAIL env var is required')
    CONTACT_NUMBER = os.environ.get('CONTACT_NUMBER')
    if CONTACT_NUMBER is None:
        raise Exception('CONTACT_NUMBER env var is required')

    # Email settings
    EMAIL_HOST = os.environ.get('EMAIL_HOST', 'smtp.gmail.com')
    EMAIL_PORT = int(os.environ.get('EMAIL_PORT', 587))
    EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER')
    if EMAIL_HOST_USER is None:
        raise Exception('EMAIL_HOST_USER env var is required')
    EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', None)
    EMAIL_ENABLED = EMAIL_HOST_PASSWORD is not None

    # The sender address the smoke test (smoke/site_smoke.py) submits the contact form with. A
    # submission from exactly this address is accepted, shown the success page and logged, and NO
    # email is sent, so the smoke test can exercise the form against production without writing to
    # the inbox. Unset (the default) turns the behaviour off. It is not a secret: the most anyone can
    # do with it is have their own submission dropped. Set it to an address nobody can write from.
    SMOKE_TEST_EMAIL = (os.environ.get('SMOKE_TEST_EMAIL') or '').strip().lower() or None

    # Phone number settings
    PHONENUMBER_DEFAULT_REGION = 'US'

# Initialize Flask app
app = Flask(__name__, static_folder='staticfiles', static_url_path='/static')
app.config.from_object(Config)

# Setup CSRF protection
csrf = CSRFProtect(app)

# Setup OpenTelemetry
setup_otel(app)

def setup_logging(app):
    """Log to stdout at INFO (DEBUG in debug mode), next to the OpenTelemetry handler.

    Not logging.basicConfig: that does nothing once the root logger has a handler, and setup_otel has
    already added one. basicConfig was used here until 2026-11, and so the root level stayed at
    WARNING, the stdout and file handlers were never installed, and every logger.info in this file
    (including "Email sent successfully") was dropped: only WARNING and above reached Loki, through
    the OpenTelemetry handler. Handlers are added directly so the order of setup_otel and this does
    not matter, and setup_otel's handler is left in place (force=True would remove it).
    """
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if app.config['DEBUG'] else logging.INFO)
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(
        '[%(asctime)s] %(levelname)s [%(name)s:%(lineno)s] %(message)s', '%Y-%m-%d %H:%M:%S'))
    root.addHandler(handler)

# Setup logging
setup_logging(app)

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)
# A constant: never build a span name from the request (see the unrouted-span rename above for why).
SMTP_SPAN_NAME = 'eastbay.smtp.send'

# Phone number validator
def validate_phone(form, field):
    if field.data:
        try:
            parsed = phonenumbers.parse(field.data, app.config['PHONENUMBER_DEFAULT_REGION'])
            if not phonenumbers.is_valid_number(parsed):
                raise ValidationError('Invalid phone number')
        except phonenumbers.NumberParseException:
            raise ValidationError('Invalid phone number')

# Contact form
class ContactForm(FlaskForm):
    name = StringField('Name', validators=[
        DataRequired(message='Name is required'),
        Length(max=1024)
    ])
    email = StringField('Email', validators=[
        DataRequired(message='Email is required'),
        Email(message='Invalid email'),
        Length(max=1024)
    ])
    phone_number = StringField('Phone Number', validators=[
        validate_phone,
        Length(max=20)
    ])
    message = TextAreaField('Message', validators=[
        DataRequired(message='Message is required'),
        Length(max=30 * 1024)
    ])

def is_smoke_test(email):
    """True if a submission is the smoke test's, which must never send an email"""
    marker = app.config.get('SMOKE_TEST_EMAIL')
    return bool(marker) and (email or '').strip().lower() == marker

# Helper function to send email
def send_email(name, email, phone_number, message):
    # Before the EMAIL_ENABLED check, so a smoke test never reaches SMTP in prod
    if is_smoke_test(email):
        logger.info('Smoke test submission accepted, no email sent')
        return

    if not app.config['EMAIL_ENABLED']:
        logger.info('Email sending is off (no EMAIL_HOST_PASSWORD), contact form accepted without sending')
        # The contents are personal data and INFO now reaches Loki, so they are logged only in debug
        # mode, where the point is to see what a form would have sent.
        if app.config['DEBUG']:
            logger.debug(f'  Name: {name}')
            logger.debug(f'  Email: {email}')
            logger.debug(f'  Phone: {phone_number}')
            logger.debug(f'  Message: {message}')
        return

    try:
        msg_body = f'From: {email}\nName: {name}\nPhone Number: {phone_number}\nMessage: {message}'
        msg = MIMEText(msg_body)
        msg['Subject'] = f'Web Form Message {datetime.now()}'
        msg['From'] = app.config['EMAIL_HOST_USER']
        msg['To'] = app.config['CONTACT_EMAIL']

        # A CLIENT span around the SMTP exchange only (connect, starttls, login, send), so a slow or failing mail
        # server shows up as its own span instead of as a slow, successful request. The attributes are the server's
        # address and port, never the sender, recipient or message. The exception is NOT recorded on the span:
        # smtplib's messages can name the recipient (SMTPRecipientsRefused carries the owner's address), and span
        # events are stored in Tempo for two weeks, so only the exception's class is kept, as error.type.
        with tracer.start_as_current_span(
            SMTP_SPAN_NAME,
            kind=SpanKind.CLIENT,
            record_exception=False,
            set_status_on_exception=False,
            attributes={'server.address': app.config['EMAIL_HOST'], 'server.port': app.config['EMAIL_PORT']},
        ) as span:
            try:
                with smtplib.SMTP(app.config['EMAIL_HOST'], app.config['EMAIL_PORT']) as server:
                    server.starttls()
                    server.login(app.config['EMAIL_HOST_USER'], app.config['EMAIL_HOST_PASSWORD'])
                    server.send_message(msg)
            except Exception as e:
                span.set_attribute('error.type', type(e).__name__)
                span.set_status(Status(StatusCode.ERROR, type(e).__name__))
                raise

        logger.info(f"Email sent successfully from {email}")
    except Exception as e:
        logger.error(f"Failed to send email: {e}")
        raise

# Routes
@app.route('/')
def home():
    form = ContactForm()
    return render_template('home.html',
                         form=form,
                         show_contact=False,
                         contact_email=app.config['CONTACT_EMAIL'],
                         contact_number=app.config['CONTACT_NUMBER'],
                         contact_number_no_space=app.config['CONTACT_NUMBER'].replace('-', '').replace('(', '').replace(')', '').replace(' ', ''))

@app.route('/send_message/', methods=['POST'])
def send_message():
    form = ContactForm()

    if form.validate_on_submit():
        try:
            send_email(
                form.name.data,
                form.email.data,
                form.phone_number.data or '',
                form.message.data
            )
            return redirect(url_for('message_successful'))
        except Exception as e:
            logger.error(f"Error sending message: {e}")
            form.errors['_general'] = ['Failed to send message. Please try again.']
            # The visitor is shown a failure on a 200 page, so the request's own span would read as a success.
            # Mark it ERROR (the collector only sets a status when there is none, so this stays).
            trace.get_current_span().set_status(Status(StatusCode.ERROR, 'contact form email failed'))

    # If validation fails, show form with errors
    return render_template('home.html',
                         form=form,
                         show_contact=True,
                         contact_email=app.config['CONTACT_EMAIL'],
                         contact_number=app.config['CONTACT_NUMBER'],
                         contact_number_no_space=app.config['CONTACT_NUMBER'].replace('-', '').replace('(', '').replace(')', '').replace(' ', ''))

@app.route('/message_successful/')
def message_successful():
    return render_template('message.html',
                         contact_email=app.config['CONTACT_EMAIL'],
                         contact_number=app.config['CONTACT_NUMBER'])

@app.route('/health')
def health():
    return 'OK', 200

# The smoke test only submits the form after it has seen the server announce, in this header, the
# address it will not send email for. If the header is missing (the setting was not deployed, or
# this code was removed) the smoke test does not submit, because the submission would send a real
# email to the owner every 15 minutes. The header is on every response so it is the same instance
# that answers the page that handles the POST.
SMOKE_HEADER = 'X-Smoke-Test-Email'

@app.after_request
def announce_smoke_email(response):
    """Tell the smoke test which sender address this server will not send email for."""
    marker = app.config.get('SMOKE_TEST_EMAIL')
    if marker:
        response.headers[SMOKE_HEADER] = marker
    return response

# Span naming for unrouted requests
#
# opentelemetry-instrumentation-flask names a server span after the matched
# Werkzeug rule, and falls back to the raw request path when nothing matches.
# This site is on the public internet, so every vulnerability scanner probing
# /.aws/credentials, /.claude/settings.json, /..\..\..\var/log/apache2/access.log
# and so on minted a brand new span name — 2,117 distinct ones by 2026-08-16,
# against 4 real routes.
#
# That is not just noise in Tempo. The collector's spanmetrics connector turns
# every distinct span name into a permanent traces_span_metrics_* series, and
# on 2026-08-16 the accumulated set grew past what Mimir accepts in a single
# request (50,713 items against an ingestion-burst-size of 50,000). Every
# metrics export was then rejected in full and retried forever, and the whole
# cluster's metrics pipeline went down with it.
#
# Collapsing unmatched requests to one constant name bounds the dimension at
# its source. The path is preserved as a span attribute, so individual probes
# are still greppable in Tempo — attributes are not spanmetrics dimensions
# unless explicitly listed, so this costs no series.
UNROUTED_SPAN_NAME = 'HTTP {method} <unrouted>'

@app.after_request
def rename_unrouted_span(response):
    """Collapse span names for requests that matched no route."""
    if request.url_rule is None:
        span = trace.get_current_span()
        if span.is_recording():
            span.update_name(UNROUTED_SPAN_NAME.format(method=request.method))
            span.set_attribute('http.unrouted_target', request.path)
    return response

# Error handlers
@app.errorhandler(403)
def forbidden(e):
    logger.warning(f"CSRF violation attempt detected. IP: {request.remote_addr}")
    logger.warning(f"Headers: {dict(request.headers)}")
    return "CSRF token missing or invalid.", 403

if __name__ == '__main__':
    # 0.0.0.0 is required, not incidental: this runs inside a container,
    # where a loopback-only bind would be unreachable from outside it.
    app.run(host='0.0.0.0', port=8000, debug=app.config['DEBUG'])  # nosec B104
