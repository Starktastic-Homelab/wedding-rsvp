FROM python:3.13.18-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-compile -r requirements.txt
COPY rsvp ./rsvp
# Compile once at build time, so the read-only root filesystem never needs __pycache__.
RUN python -m compileall -q rsvp

USER 1001:1001
EXPOSE 8080 8081
ENTRYPOINT ["python", "-m", "rsvp"]
CMD ["serve"]
