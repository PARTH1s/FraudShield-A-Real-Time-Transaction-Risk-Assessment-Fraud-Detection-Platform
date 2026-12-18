# Deployment

FraudShield runs on one Linux server with Docker Compose. Caddy sits in front and gets the
HTTPS certificate by itself.

```
internet ──443──► caddy ──► api (4 workers) ──► postgres
                                 │                  ▲
                                 └──► redis ◄── worker, beat
```

`docker-compose.prod.yml` changes these things compared with local use:

| | Local | Production |
| --- | --- | --- |
| Reachable from outside | nothing (ports bound to 127.0.0.1) | Caddy only, on 80 and 443 |
| PostgreSQL and Redis ports | published on 127.0.0.1 | not published at all |
| Self-registration | on | off (`403 REGISTRATION_DISABLED`) |
| Example secrets from `.env.example` | accepted | the app refuses to start |
| Demo users (`scripts.seed_database`) | allowed | refused |

## Steps

You need a server with Docker Engine and Compose v2.24.4 or newer (for `!reset`), ports 80
and 443 open, and a domain whose DNS `A` record points at the server.

```bash
git clone https://github.com/PARTH1s/FraudShield-A-Real-Time-Transaction-Risk-Assessment-Fraud-Detection-Platform.git fraudshield
cd fraudshield
cp .env.example .env
```

Edit `.env`:

```bash
DOMAIN=fraudshield.example.com
POSTGRES_PASSWORD=...      # openssl rand -hex 24
DATABASE_URL=postgresql://frauduser:<the same password>@postgres:5432/fraudshield
JWT_SECRET_KEY=...         # openssl rand -hex 32
```

Start it and create the first admin:

```bash
alias prod='docker compose -f docker-compose.yml -f docker-compose.prod.yml'
prod up -d --build
prod exec api python -m scripts.create_admin --email you@example.com --name "You" --password "..."
curl https://fraudshield.example.com/health/ready
```

## Operating it

```bash
git pull && prod up -d --build                      # update; migrations run before the API starts
prod logs -f api worker                             # logs
prod exec -T postgres pg_dump -U frauduser fraudshield | gzip > backup.sql.gz
```

- On a small server, set `WEB_CONCURRENCY` in `.env` to the number of CPU cores.
- **Updates cause a few seconds of downtime** while the API container is replaced. Clients can
  retry safely because of the `Idempotency-Key`.
- Backups are manual here. Schedule the dump and copy it off the server.
- There is no rate limit on login yet. Add one before exposing this to real users.

## What was tested

The production stack was run locally with `DOMAIN=localhost` (Caddy then uses its own local
certificate): HTTPS and the redirect from HTTP, registration refused, demo data refused,
example secrets refused, only ports 80 and 443 published, admin created and logged in. It
has not been run on a public server with a real certificate yet.
