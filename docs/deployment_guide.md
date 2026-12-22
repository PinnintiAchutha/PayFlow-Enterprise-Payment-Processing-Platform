# PayFlow Enterprise Deployment Guide

PayFlow supports local development, Docker Compose staging, and hardened production deployments backed by PostgreSQL 16, Redis 7, Nginx TLS termination, and systemd.

## 1. Environment Configuration

PayFlow uses `pydantic-settings` (`PAYFLOW_*` environment variables). Required production variables:

- `PAYFLOW_ENVIRONMENT=production`
- `PAYFLOW_DATABASE_URL=postgresql+psycopg2://<user>:<password>@<host>:5432/payflow`
- `PAYFLOW_REDIS_URL=redis://<host>:6379/0`
- `PAYFLOW_SECRET_KEY=<high-entropy-secret-at-least-32-characters>`

Optional tuning flags:

- `PAYFLOW_RATE_LIMIT_ENABLED=true`
- `PAYFLOW_CACHE_ENABLED=true`
- `PAYFLOW_LOG_FORMAT=json`

> [!NOTE]
> No third-party payment gateway keys, cloud IAM secrets, or external webhook API keys are needed; PayFlow uses internal offline simulators.

## 2. Docker Production Stack (`deployment/compose/docker-compose.prod.yml`)

```bash
export POSTGRES_PASSWORD="<strong-db-password>"
export PAYFLOW_SECRET_KEY="<strong-jwt-secret-min-32-chars>"
docker compose -f deployment/compose/docker-compose.prod.yml up -d --build
```

The `migrate` service executes `alembic upgrade head` automatically before starting the multi-worker `uvicorn` API container (`deployment/docker/Dockerfile.prod`) running as non-root user `payflow`.

## 3. Bare-Metal / VM Systemd + Nginx

1. Install Python 3.12+, dependencies (`pip install -r requirements.txt`), and place environment secrets in `/etc/payflow/payflow.env`.
2. Install [payflow.service](file:///c:/Users/DELL/OneDrive/Desktop/payflow/deployment/systemd/payflow.service) into `/etc/systemd/system/payflow.service`, reload systemd, and start the service.
3. Configure [payflow.conf](file:///c:/Users/DELL/OneDrive/Desktop/payflow/deployment/nginx/payflow.conf) in `/etc/nginx/sites-available/payflow.conf` with TLS certificates for HTTPS termination, static asset caching, and per-route rate limiting.
4. Probe `/health` and `/ready` to verify live database readiness before routing traffic.
