# infra

Local development infrastructure. `docker-compose.yml` (Postgres, Redis, Mailpit) is added in subphase **1B**; Qdrant joins in **5A**.

Container data lives in named Docker volumes, never in this folder. `infra/data/` is git-ignored in case a bind mount is ever used.
