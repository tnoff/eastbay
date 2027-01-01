FROM python:3.15-slim-bookworm@sha256:d774b04182cb28e408cc2857045ca7de23fcd4e813e901ea7c7038c0f43c8017

# Update to latest for security fixes
RUN apt-get update && \
    apt-get upgrade -y --no-install-recommends && \
    rm -rf /var/lib/apt/lists/*

RUN mkdir -p /opt/web
COPY templates/ /opt/web/templates
COPY staticfiles /opt/web/staticfiles
COPY startup.sh requirements.txt app.py /opt/web/
RUN chmod +x /opt/web/startup.sh

# Smoke test, run by the CronJobs and the post-deploy Job in tnoff/docker-apps
# (apps/eastbaymassage/smoke-*.yaml, smoke/eastbaymassage/) with this image, so the test that runs is
# always the one written for the site that is deployed. Standard library only.
COPY smoke/site_smoke.py /usr/local/bin/site-smoke
RUN chmod 0555 /usr/local/bin/site-smoke

RUN pip install -r /opt/web/requirements.txt
RUN rm /opt/web/requirements.txt

# Create non-root user and set ownership
RUN useradd -r -u 1000 -m -s /bin/bash appuser && \
    chown -R appuser:appuser /opt/web

USER appuser

CMD ["/opt/web/startup.sh"]