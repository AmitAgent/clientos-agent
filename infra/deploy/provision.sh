#!/usr/bin/env bash
# 15G: one-time setup of a ClientOS environment on Google Cloud (staging first, then production).
#
#   ENVIRONMENT=staging GCP_PROJECT=my-project GCP_REGION=asia-south1 infra/deploy/provision.sh
#
# Creates (idempotent where gcloud allows): Artifact Registry, Cloud SQL Postgres 16, a Cloud
# Storage bucket for backups, Secret Manager secrets (empty: fill them in afterwards), the
# runtime and deploy service accounts with least privilege, and Workload Identity Federation
# for GitHub Actions. Redis (Upstash) and Qdrant Cloud are created in their own consoles; see
# docs/DEPLOYMENT.md. Read the script before running it: it creates billable resources.
set -euo pipefail

: "${ENVIRONMENT:?set ENVIRONMENT=staging or production}"
: "${GCP_PROJECT:?set GCP_PROJECT}"
: "${GCP_REGION:=asia-south1}"
: "${GITHUB_REPO:?set GITHUB_REPO=owner/repo for keyless deploys}"
SQL_TIER="${SQL_TIER:-db-f1-micro}"
ENV="$ENVIRONMENT"
SQL_INSTANCE="clientos-${ENV}"
BUCKET="${GCP_PROJECT}-clientos-${ENV}-backups"
RUNTIME_SA="clientos-${ENV}-run@${GCP_PROJECT}.iam.gserviceaccount.com"
DEPLOY_SA="clientos-deploy@${GCP_PROJECT}.iam.gserviceaccount.com"

gc() { gcloud --project "$GCP_PROJECT" "$@"; }

echo "== APIs"
gc services enable run.googleapis.com sqladmin.googleapis.com secretmanager.googleapis.com \
  artifactregistry.googleapis.com iamcredentials.googleapis.com cloudscheduler.googleapis.com \
  storage.googleapis.com

echo "== Artifact Registry (images are mirrored here from GHCR by the deploy script)"
gc artifacts repositories describe clientos --location "$GCP_REGION" >/dev/null 2>&1 ||
  gc artifacts repositories create clientos --repository-format docker --location "$GCP_REGION"

echo "== Cloud SQL (Postgres 16, automated daily backups, point-in-time recovery)"
if ! gc sql instances describe "$SQL_INSTANCE" >/dev/null 2>&1; then
  gc sql instances create "$SQL_INSTANCE" --database-version POSTGRES_16 --tier "$SQL_TIER" \
    --region "$GCP_REGION" --storage-size 10 --storage-auto-increase \
    --backup-start-time 20:30 --enable-point-in-time-recovery --retained-backups-count 14 \
    --retained-transaction-log-days 7
fi
gc sql databases describe clientos --instance "$SQL_INSTANCE" >/dev/null 2>&1 ||
  gc sql databases create clientos --instance "$SQL_INSTANCE"
if ! gc sql users list --instance "$SQL_INSTANCE" --format 'value(name)' | grep -qx clientos; then
  DB_PASSWORD="$(openssl rand -base64 30 | tr -d '/+=' | cut -c1-32)"
  gc sql users create clientos --instance "$SQL_INSTANCE" --password "$DB_PASSWORD"
  CONNECTION="$(gc sql instances describe "$SQL_INSTANCE" --format 'value(connectionName)')"
  printf '%s' "postgresql+asyncpg://clientos:${DB_PASSWORD}@/clientos?host=/cloudsql/${CONNECTION}" |
    gc secrets create "clientos-${ENV}-database-url" --data-file=- 2>/dev/null ||
    printf '%s' "postgresql+asyncpg://clientos:${DB_PASSWORD}@/clientos?host=/cloudsql/${CONNECTION}" |
      gc secrets versions add "clientos-${ENV}-database-url" --data-file=-
  unset DB_PASSWORD
fi

echo "== Backup bucket (nightly logical dumps and Qdrant snapshots, 15H)"
gcloud storage buckets describe "gs://${BUCKET}" --project "$GCP_PROJECT" >/dev/null 2>&1 ||
  gcloud storage buckets create "gs://${BUCKET}" --project "$GCP_PROJECT" \
    --location "$GCP_REGION" --uniform-bucket-level-access --public-access-prevention
cat > /tmp/clientos-lifecycle.json <<'JSON'
{"rule": [{"action": {"type": "Delete"}, "condition": {"age": 35}}]}
JSON
gcloud storage buckets update "gs://${BUCKET}" --lifecycle-file /tmp/clientos-lifecycle.json

echo "== Secrets (created empty; add values with: gcloud secrets versions add NAME --data-file=-)"
for name in jwt-secret field-encryption-keys redis-url qdrant-api-key groq-api-key \
  ses-access-key-id ses-secret-access-key whatsapp-access-token whatsapp-app-secret \
  sentry-dsn metrics-token; do
  gc secrets describe "clientos-${ENV}-${name}" >/dev/null 2>&1 ||
    gc secrets create "clientos-${ENV}-${name}" --replication-policy automatic
done
gc secrets versions list "clientos-${ENV}-jwt-secret" --limit 1 --format 'value(name)' | grep -q . ||
  openssl rand -base64 48 | tr -d '\n' | gc secrets versions add "clientos-${ENV}-jwt-secret" --data-file=-
gc secrets versions list "clientos-${ENV}-field-encryption-keys" --limit 1 --format 'value(name)' | grep -q . ||
  python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode(),end='')" |
    gc secrets versions add "clientos-${ENV}-field-encryption-keys" --data-file=-

echo "== Service accounts"
gc iam service-accounts describe "$RUNTIME_SA" >/dev/null 2>&1 ||
  gc iam service-accounts create "clientos-${ENV}-run" --display-name "ClientOS ${ENV} runtime"
for role in roles/cloudsql.client roles/secretmanager.secretAccessor roles/run.invoker; do
  gc projects add-iam-policy-binding "$GCP_PROJECT" --member "serviceAccount:${RUNTIME_SA}" \
    --role "$role" --condition None >/dev/null
done
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --member "serviceAccount:${RUNTIME_SA}" --role roles/storage.objectAdmin >/dev/null
gc iam service-accounts describe "$DEPLOY_SA" >/dev/null 2>&1 ||
  gc iam service-accounts create clientos-deploy --display-name "ClientOS GitHub deploys"
for role in roles/run.admin roles/artifactregistry.writer roles/cloudscheduler.admin; do
  gc projects add-iam-policy-binding "$GCP_PROJECT" --member "serviceAccount:${DEPLOY_SA}" \
    --role "$role" --condition None >/dev/null
done
gc iam service-accounts add-iam-policy-binding "$RUNTIME_SA" \
  --member "serviceAccount:${DEPLOY_SA}" --role roles/iam.serviceAccountUser >/dev/null

echo "== Workload Identity Federation for GitHub Actions (no long-lived keys)"
gc iam workload-identity-pools describe github --location global >/dev/null 2>&1 ||
  gc iam workload-identity-pools create github --location global --display-name GitHub
gc iam workload-identity-pools providers describe github --location global \
  --workload-identity-pool github >/dev/null 2>&1 ||
  gc iam workload-identity-pools providers create-oidc github --location global \
    --workload-identity-pool github --issuer-uri https://token.actions.githubusercontent.com \
    --attribute-mapping "google.subject=assertion.sub,attribute.repository=assertion.repository" \
    --attribute-condition "assertion.repository=='${GITHUB_REPO}'"
POOL="$(gc iam workload-identity-pools describe github --location global --format 'value(name)')"
gc iam service-accounts add-iam-policy-binding "$DEPLOY_SA" \
  --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/${POOL}/attribute.repository/${GITHUB_REPO}" >/dev/null

cat <<DONE

Done. Set these GitHub environment variables for "${ENV}" (Settings -> Environments):
  GCP_PROJECT=${GCP_PROJECT}
  GCP_REGION=${GCP_REGION}
  GCP_IMAGE_REPOSITORY=${GCP_REGION}-docker.pkg.dev/${GCP_PROJECT}/clientos
  GCP_DEPLOY_SERVICE_ACCOUNT=${DEPLOY_SA}
  GCP_WORKLOAD_IDENTITY_PROVIDER=${POOL}/providers/github
  API_BASE_URL / WEB_BASE_URL  (after the domain is mapped)
and the GitHub environment secret DATABASE_URL (a direct or proxied URL the migrate job can
reach; see docs/DEPLOYMENT.md). Then fill the empty secrets listed above.
DONE
