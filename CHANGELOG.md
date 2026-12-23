# Changelog

All notable changes to the Eastbay website will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.0.12] - 2026-12-22

### Changed

- The smoke test sends the user agent `tnoff-smoke/eastbay`, so its requests can be told apart from visitors in traces

## [0.0.11] - 2026-12-22

### Changed

- Bumped phonenumbers to v9.0.46

## [0.0.10] - 2026-12-22

### Changed

- Bumped email-validator to v2.4.0

## [0.0.9] - 2026-12-22

### Changed

- Bumped opentelemetry-sdk to v1.46.2

## [0.0.8] - 2026-12-22

### Changed

- Bumped wtforms to v3.3.2

## [0.0.7] - 2026-12-22

### Changed

- Bumped gunicorn to v27

## [0.0.6] - 2026-12-22

### Changed

- feat(otel): trace the SMTP send as its own client span and mark the request ERROR when the email fails

## [0.0.5] - 2026-11-28

### Changed

- Fix logging: the root logger stayed at WARNING and had only the OpenTelemetry handler, because `logging.basicConfig` does nothing once a handler exists, so every `logger.info` (including "Email sent successfully") was dropped and only WARNING and above reached Loki. `setup_logging` now sets INFO (DEBUG in debug mode) and adds the stdout handler, keeping the OTel handler. The rotating log file, which was never written, and `LOG_FILE` are removed. The no-password branch logs the submitted contents only in debug mode.

## [0.0.4] - 2026-11-28

### Changed

- Add a smoke test (`smoke/site_smoke.py`, in the image as `site-smoke`) and a public probe workflow (`smoke-public.yml`, every 15 minutes, plus a certificate check). A new `SMOKE_TEST_EMAIL` setting makes the contact form accept a submission from that one address without sending an email, and announce it in an `X-Smoke-Test-Email` header; the smoke test posts the form only after it sees the header. Optional `--smtp-auth` logs in to the mail server without sending.

## [0.0.3] - 2026-10-20

### Changed

- chore(deps): update python docker tag to v3.15

## [0.0.2] - 2026-08-23

### Changed

- Requests to `/health` are no longer traced. The endpoint is called by the kubelet's readiness and liveness probes and by nothing else, at roughly 330 probes for every real page view, so every trace this site produced was a probe landing as its own single-span trace. Other routes, including unmatched ones, are traced exactly as before.

## [0.0.1] - 2026-03-29

### Added

- Initial versioned release.
