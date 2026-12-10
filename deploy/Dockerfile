# The service with everything it needs. Built from the repository's root:
#   docker build -f deploy/Dockerfile -t zxanner .

FROM node:22-slim AS ui
WORKDIR /src/ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY ui ./
RUN npm run build

FROM python:3.12-slim-trixie AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/zxanner
WORKDIR /src
COPY . .
COPY --from=ui /src/packages/zxanner-service/zxanner_service/web packages/zxanner-service/zxanner_service/web
# The command, the service and the backends, as locked; none of the developer's tools.
RUN uv sync --locked --no-dev --no-editable --package zxanner-cli

FROM python:3.12-slim-trixie
RUN apt-get update -q \
 && apt-get install -qy --no-install-recommends \
      tesseract-ocr tesseract-ocr-eng tesseract-ocr-deu tesseract-ocr-pol tesseract-ocr-osd \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/zxanner /opt/zxanner
RUN useradd --uid 10001 --create-home zxanner && install -d -o zxanner /data
USER zxanner
ENV PATH=/opt/zxanner/bin:$PATH ZXANNER_DATA=/data
VOLUME /data
EXPOSE 8420
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s CMD ["python", "-c", \
  "import urllib.request as u; u.urlopen('http://127.0.0.1:8420/api/health', timeout=4)"]
# Every address of the container; who can reach it is decided by how it is run.
CMD ["zx", "serve", "--host", "0.0.0.0"]
