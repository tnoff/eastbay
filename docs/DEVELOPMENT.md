# Development

Local dev setup, tests, and Docker build. User-facing description of
the site and its env-var schema live in [README.md](README.md); for
non-obvious code internals see [AGENTS.md](AGENTS.md).

## Prerequisites

- Python 3.14 (matches `Dockerfile`'s `python:3.14-slim-bookworm` base)
- Docker (for the production-image build)

## Setup

```bash
virtualenv venv
source venv/bin/activate
pip install -r requirements.txt
```

To run in dev mode without setting `FLASK_SECRET_KEY`, drop a file
named `secret_key` (any content) in the repo root — `app.py` detects
its presence and switches on debug mode.

```bash
echo dev > secret_key
```

## Running locally

Flask dev server (debug mode if `secret_key` file is present):

```bash
python app.py
# → http://localhost:8000
```

Production-equivalent with gunicorn:

```bash
gunicorn --bind 0.0.0.0:8000 --workers 4 app:app
```

To exercise the contact-form email path without spamming a real
inbox, leave `EMAIL_HOST_PASSWORD` unset — `app.py` skips the SMTP
call and logs the form payload to stdout instead.

## Tests

Plain `unittest`:

```bash
python -m unittest test_app.py            # all
python -m unittest -v test_app.py         # verbose
python -m unittest test_app.FlaskAppTestCase
python -m unittest test_app.FlaskAppTestCase.test_home_page_loads
```

`test_app.py` covers:

- Route accessibility / rendering (`FlaskAppTestCase`)
- Form validation + submission, including CSRF
- Email delivery (with `smtplib.SMTP` mocked)
- Per-field validators (`ContactFormTestCase`)

`test_smoke.py` runs `smoke/site_smoke.py` against the real app on a local port (a healthy app passes,
a server without `SMOKE_TEST_EMAIL` is never posted to, nothing listening fails) and tests `--smtp-auth`
with `smtplib` mocked. It needs `FLASK_SECRET_KEY` set, like the rest.

There is no coverage gate.

## Smoke test

```bash
FLASK_SECRET_KEY=dev python -m unittest test_smoke.py
SMOKE_BASE_URL=http://localhost:8000 SMOKE_TEST_EMAIL=smoke-test@example.com python smoke/site_smoke.py
```

Run the second against a local app started with `SMOKE_TEST_EMAIL=smoke-test@example.com` and
`EMAIL_HOST_PASSWORD` unset. It is standard library only on purpose (it runs from the production image).

## Docker build

```bash
docker build -t eastbay-massage .
docker run --rm -p 8000:8000 \
  -e FLASK_SECRET_KEY=dev \
  -e CONTACT_EMAIL=test@example.com \
  -e CONTACT_NUMBER=555-1234 \
  -e EMAIL_HOST_USER=test@example.com \
  eastbay-massage
```

`startup.sh` is the container entrypoint and runs gunicorn with 4
workers on port 8000.

## CI / release

CI is GitHub Actions. Three files in `.github/workflows/` carry the pipeline, plus the public smoke probe and the
fleet failure notifier. Shared logic comes from `tnoff/github-workflows`, SHA-pinned and kept current by Renovate.

**`ci.yml`** runs on pull requests. `CI result` is the one context the branch ruleset requires.

| Job | What it does |
|---|---|
| `Detect what changed` | Decides which of the others a PR needs, from the files it changes (an allow-list) |
| `Secrets, pre-commit and workflow contracts` | Secret scan (always), pre-commit (bandit; when `*.py` or the pre-commit config changed), the workflow contracts check (when `.github/` changed) |
| `Spellcheck` | `spellcheck.yml` in the prebuilt `ci-base-images:spellcheck` container, over the rendered pages. Only when `templates/` changed |
| `Build and scan image` | `docker-build-check.yml`: builds the Dockerfile and scans the image. Only when `Dockerfile`, `requirements.txt`, `app.py`, `startup.sh`, `templates/`, `staticfiles/` or `smoke/` changed. Pushes nothing |
| `Bump version` | On `renovate/dev-*` PRs: bumps `VERSION` and writes a changelog fragment |

**`cd.yml`** runs on every push to `main`, and one run does what that push needs:

* `Release` mirrors the repo to its GitLab copy on every push. When `VERSION` changed it also folds the changelog
  fragments, tags the commit and creates the GitHub release, all in the one run.
* `Push image` and `Trigger docker-apps bump` run only when `VERSION` changed **and** an image input changed
  (`Dockerfile`, `requirements.txt`, `app.py`, `startup.sh`, `templates/`, `staticfiles/` or `smoke/`): they build and push the image to OCIR (logging in with a short-lived token from the job's GitHub OIDC
  identity), then send `repository_dispatch` (`bump_source: eastbay`) to `docker-apps`, whose `bump-image-pin.yml` opens
  the PR that bumps the pin. So an image change that does not bump `VERSION` ships nothing until the next bump.
* `Publish TechDocs` publishes this site to Backstage when `docs/`, `mkdocs.yml`, `catalog-info.yaml` or the root
  README changed.

**`scheduled.yml`** runs weekly, and by hand from the Actions tab: Renovate and stale-branch pruning. A manual run
does Renovate only, unless you tick branch cleanup.

**`smoke-public.yml`** runs `smoke/site_smoke.py` against https://eastbaymassageandlymph.com every 15 minutes from a GitHub runner (dispatched from the cluster; its `schedule:` is a backup), checks the certificate, and posts to `#smoke-tests` on failure. See the Smoke test section of [README.md](README.md). It is deliberately its own file.

Renovate's code updates go on `renovate/dev-` branches, which bump `VERSION`. Everything that is not code (action and
workflow pins, pre-commit hooks) is one grouped `ci tooling` PR with no bump, so it never releases.

`VERSION` is the single source of truth: bump it and add a changelog fragment, and CI tags the commit and pushes the
new image. Don't tag manually.

There is no test execution or coverage gate in CI; `test_app.py` only runs locally (see [Tests](#tests)).
