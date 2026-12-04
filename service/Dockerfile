# Site service image. Build from the repository root:
#   docker build -f service/Dockerfile -t mfg-site-service .
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /src

COPY contracts ./contracts
COPY sim ./sim
COPY modules ./modules
COPY adapters ./adapters
COPY runtime ./runtime
COPY service ./service

RUN pip install ./contracts ./sim \
        ./modules/access ./modules/change ./modules/recipe ./modules/collection \
        ./modules/traces ./modules/spc ./modules/fdc ./modules/facility \
        ./modules/maintenance ./modules/quality "./modules/control[online]" \
        ./adapters/opcua ./runtime "./service[opcua]" \
 && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin mfg \
 && mkdir -p /data /config && chown mfg /data

USER mfg
WORKDIR /data
EXPOSE 8000
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

CMD ["mfg-service", "run", "--config", "/config/site.toml", "--trusted-proxy", "*"]
