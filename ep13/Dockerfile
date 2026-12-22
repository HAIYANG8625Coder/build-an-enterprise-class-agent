# Episode 12. One image for all three programs (service, egress proxy, front door). Pin the base by tag here;
# pin by digest for a real release (docker buildx imagetools inspect python:3.12-slim).
FROM python:3.12-slim
ARG ANTHROPIC_VERSION=0.125.0
RUN pip install --no-cache-dir "anthropic==${ANTHROPIC_VERSION}"
# /var/lib/agentd holds the service's own files (database, audit log: mode 0700, root only) and tenants/. Each tenant's
# folder inside tenants/ belongs to a Linux user of its own (numbers above 20000, made by provision.py).
RUN mkdir -p /var/lib/agentd/tenants && chmod 0711 /var/lib/agentd/tenants
WORKDIR /app
COPY service/ service/
COPY engine/ engine/
COPY config/ config/
COPY tools/ tools/
COPY sandbox/ sandbox/
COPY egress/ egress/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
CMD ["python3", "service/agentd.py"]
