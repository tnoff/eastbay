# AGENTS.md

Guidance for AI coding agents working in this repository. For an
overview of the site, env-var schema, and routes see [README.md](README.md);
for local setup, tests, and Docker build see [DEVELOPMENT.md](DEVELOPMENT.md).

## What this is

Single-file Flask app (`app.py`) with a Jinja2 template directory and
a static-files directory. Everything — config loading, OpenTelemetry
setup, the contact form, email delivery, route handlers, error
handlers — lives in `app.py`. There is no application factory and no
blueprint structure; if you need to add a route, add it to `app.py`.

```
.
├── app.py             # Everything
├── templates/         # base.html, home.html, message.html
├── staticfiles/       # CSS, JS, images
├── test_app.py        # unittest tests
├── test_smoke.py      # smoke/site_smoke.py against the real app
├── smoke/site_smoke.py # Smoke test, in the image as /usr/local/bin/site-smoke
├── startup.sh         # Container entrypoint (runs gunicorn)
├── Dockerfile         # python:3.14-slim-bookworm
├── docker-compose.yml # Local dev convenience
├── requirements.txt
├── VERSION            # source of truth for release tagging
├── mkdocs.yml          # Backstage TechDocs site config
└── docs/
    ├── README.md       # Symlink to ../README.md (single copy for GitHub + TechDocs)
    ├── DEVELOPMENT.md  # Local setup, tests, CI
    ├── AGENTS.md       # This file
    └── CONTRIBUTING.md # Canonical-remote statement
```

## Non-obvious internals

### Dev vs prod is detected by the `secret_key` *file*

`app.py` checks for a file named `secret_key` in the working directory
on startup. If present, the app runs in **debug mode** and uses the
file contents as the Flask secret key. If absent, the app reads
`FLASK_SECRET_KEY` from the environment. `FORCE_DEBUG=1` overrides to
debug mode regardless.

This dual mechanism exists because containers in dev sometimes have
the file mounted but no env var; prod has the env var but no file. If
you change the detection logic, both paths need to keep working.

### Email is opt-in via `EMAIL_HOST_PASSWORD`

The contact form submission code calls `smtplib.SMTP` **only if**
`EMAIL_HOST_PASSWORD` is set. With it unset (the default in dev), the
form payload is logged to stdout and the user still sees the success
page. This is intentional — it keeps local dev from spamming a real
inbox.

If you ever consolidate the `if EMAIL_HOST_PASSWORD` guard, preserve
the "log and succeed" behaviour for the unset case. Failing the
submission silently when the operator forgot to set a password would
be a worse UX than continuing.

### `SMOKE_TEST_EMAIL` and the `X-Smoke-Test-Email` header exist so a smoke test never emails the owner

`send_email()` returns before any SMTP work when the submission's address equals `SMOKE_TEST_EMAIL`
(checked first, so it also applies when `EMAIL_HOST_PASSWORD` is set). `announce_smoke_email` puts that
address in an `X-Smoke-Test-Email` header on every response, and `smoke/site_smoke.py` posts the form
only after it sees the header. **The pair is a safety interlock: if you change either half, keep the
other.** Removing the skip while the header is still sent would make the smoke test email the owner
every 15 minutes; the header is what stops it when the setting is simply not deployed. The tests in
`SmokeTestEmailTestCase` and `test_smoke.py` hold both.

The smoke test also runs from the image in docker-apps (stdlib only, no pip) and from
`smoke-public.yml`, so `smoke/site_smoke.py` must stay standard library only. `smoke/` is in the
image-input filter in `ci.yml` and `cd.yml` (kept identical): a script change builds a new image once `VERSION` is bumped.
Every request carries the user agent `tnoff-smoke/eastbay`; the collector tags those server spans `traffic=smoke` (a span
attribute in Tempo, not a metric label), so probes can be told apart from visitors. Keep that user agent.
A missing CSRF token is a 400 from Flask-WTF, not the 403 the app's own handler returns.

### OTel is unconditional

`setup_otel(app)` runs at import time and registers OTLP exporters
unconditionally. Without an OTLP collector reachable at the SDK's
default endpoint, exports fail but the app still works. In local dev
this generates warning logs; if you want them silent, set
`OTEL_SDK_DISABLED=true`. Don't add an in-code gate to disable OTel
based on env — the SDK already has one.

### `/health` is excluded from tracing

`EXCLUDED_URLS` is passed to `FlaskInstrumentor().instrument_app`, and
currently holds one anchored pattern: `/health$`. The kubelet probes
that endpoint every few seconds and nothing else calls it — roughly 330
probes for every real page view — so tracing it meant this site's entire
span output was probes, each landing as its own single-span trace.

The `$` is load-bearing: `excluded_urls` patterns are `re.search`ed
against the full request URL, so an unanchored `/health` would also
silently untrace a future `/health-tips` page. There is a test for
exactly that.

To exclude another path, add it to the same comma-separated string —
don't call `instrument_app` twice.

### The SMTP send is its own CLIENT span (`eastbay.smtp.send`)

`send_email` wraps the SMTP exchange (connect, starttls, login, send) in a CLIENT span, so a slow or refusing mail
server is visible instead of hiding inside a successful request. On failure the span is ERROR with `error.type` set
to the exception's class, and the request's server span is marked ERROR too: the visitor gets the form back on a 200,
so without that the request would read as a success.

Two things are deliberate. The span carries only `server.address` and `server.port`, never the sender, recipient or
message. And the exception is **not** recorded on the span (`record_exception=False`): smtplib's messages can name the
recipient (`SMTPRecipientsRefused` carries the owner's address) and span events are stored for two weeks. Keep both if
you touch it. There is no span when email is off or for a smoke submission, because neither reaches SMTP.

### `phonenumbers` validation, not WTForms

Phone numbers are validated by calling `phonenumbers.parse(..., 'US')`
directly inside a custom WTForms validator, not via a third-party
WTForms-phonenumbers extension. Region defaults to `US`. If we need
to accept international numbers, lift the region default — don't
add another library.

### Static files served by Flask in both modes

Even in production (gunicorn), static files are served by Flask, not
by a fronting nginx. This works because the container sits behind
ingress-nginx in the cluster and the request volume is low. If
traffic ever matters, the right fix is to add a `Cache-Control` header
on `/static/`, not to add a nginx sidecar.

### Logging is configured by `setup_logging`, not `logging.basicConfig`

`setup_otel` adds an OpenTelemetry handler to the root logger first, and `logging.basicConfig` does
nothing once the root logger has a handler. It was used here until 2026-11, and the result was a root
level of WARNING, no stdout handler and no file, so every `logger.info` was silently dropped and only
WARNING and above reached Loki. `setup_logging` sets the root level and adds the stdout handler
directly, and leaves the OTel handler alone (do not use `basicConfig(force=True)`: it removes it).
There is no log file. `TestLogging` holds this: if a change makes INFO disappear again it fails.

Because INFO now reaches Loki, never log personal data from the contact form above DEBUG; the
no-password branch of `send_email` logs the contents only in debug mode.

## Observability

`telemetry.yaml` declares every span, logger and route this service emits. It is written by hand: the tests are
`unittest`, so the pytest plugin that checks the manifest in other repos does not run here, and the live reconcile
(tnoff/docker-apps#2341) is what catches a drift. **Add to it in the same change that adds a span, a logger or a
route.** The only span the app names itself is `eastbay.smtp.send`; every other span name comes from the Flask
instrumentation, and `HTTP <METHOD> <unrouted>` is the constant `rename_unrouted_span` gives a request that matched no
route.

`observability/` is what Flux applies to Grafana (a folder, one dashboard and three alert rules: span success, spans absent and latency): the Grafana Operator
turns it into resources in the `monitoring` namespace. The dashboard and the rules were printed by
`observability-lint generate-dashboard --kind web` and `generate-rules` and are edited like any file: nothing
regenerates them. CI runs `observability-lint check .` against `telemetry.yaml` and a `kubectl kustomize` render when
`observability/` or `telemetry.yaml` changes. Two choices are deliberate:

- The dashboard's "Warnings and errors" panel leaves out one line, the OpenTelemetry Flask instrumentation's
  `span missing at _start_response(400 ...)` warning. The smoke test posts a form without a CSRF token on purpose
  every 15 minutes, and that warning was every WARN the site logged. Remove the filter if the instrumentation stops
  logging it.
- A request counts as a success below HTTP 500, and the smoke probes are counted as requests (on a quiet site they are
  most of them).
- The "Edge (ingress-nginx)" row is not the app's own telemetry: it reads what ingress-nginx saw for this site, which
  includes requests that failed before reaching a pod (a 502 or 503 while the deployment rolls) and so never reach the
  panels above. The collector names each ingress server span `ingress <app>` from the request's host
  (tnoff/docker-apps `monitoring/collector/config.yaml`), so the span is `ingress eastbay`; that name is declared under
  `external_spans` in `observability/lint.yaml` so the lint checks it. It counts public traffic only: the in-cluster smoke
  runs bypass the ingress. If the site's host changes, change both the collector rule and the declaration.

## Conventions

- New routes go in `app.py` next to the existing handlers, not in a
  separate module.
- New env vars get a default in `Config` and a row in
  [README.md](README.md#configuration).
- New tests go in `test_app.py` mirroring the existing
  `FlaskAppTestCase` / `ContactFormTestCase` split.
