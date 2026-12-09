# infra

Local development infrastructure. `docker-compose.yml` (Postgres, Redis, Mailpit) was added in subphase **1B** (see `docs/DEV_SETUP.md`); Qdrant joins in **5A**.

Container data lives in named Docker volumes, never in this folder. `infra/data/` is git-ignored in case a bind mount is ever used.
