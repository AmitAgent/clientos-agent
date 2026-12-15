#!/usr/bin/env bash
# 15G: deploy one tagged release to Cloud Run (called by .github/workflows/deploy.yml, or by
# hand with the same variables). Images come from GHCR and are mirrored into Artifact Registry,
# which Cloud Run pulls from. Three services: the API, the worker (always on, CPU not
# throttled, one instance) and the web frontend.
set -euo pipefail
: "${TAG:?}" "${ENVIRONMENT:?}" "${GCP_PROJECT:?}" "${GCP_REGION:?}" "${IMAGE_MIRROR:?}"
OWNER="${GITHUB_REPOSITORY_OWNER:-$(echo "${GITHUB_REPOSITORY:-x/x}" | cut -d/ -f1)}"
ENV="$ENVIRONMENT"
RUNTIME_SA="clientos-${ENV}-run@${GCP_PROJECT}.iam.gserviceaccount.com"
CONNECTION="$(gcloud sql instances describe "clientos-${ENV}" --project "$GCP_PROJECT" --format 'value(connectionName)')"
API_BASE_URL="${API_BASE_URL:-}"
WEB_BASE_URL="${WEB_BASE_URL:-}"

mirror() {
  local name="$1"
  local src="ghcr.io/${OWNER,,}/${name}:${TAG}"
  local dst="${IMAGE_MIRROR}/${name}:${TAG}"
  gcloud auth configure-docker "${GCP_REGION}-docker.pkg.dev" --quiet
  docker pull "$src" && docker tag "$src" "$dst" && docker push "$dst" >&2
  echo "$dst"
}
BACKEND="$(mirror clientos-backend)"
FRONTEND="$(mirror clientos-frontend)"

secret() { echo "$1=clientos-${ENV}-$2:latest"; }
SECRETS=$(IFS=,; echo "$(secret DATABASE_URL database-url),$(secret JWT_SECRET jwt-secret),$(secret FIELD_ENCRYPTION_KEYS field-encryption-keys),$(secret REDIS_URL redis-url),$(secret QDRANT_API_KEY qdrant-api-key),$(secret GROQ_API_KEY groq-api-key),$(secret AWS_ACCESS_KEY_ID ses-access-key-id),$(secret AWS_SECRET_ACCESS_KEY ses-secret-access-key),$(secret WHATSAPP_ACCESS_TOKEN whatsapp-access-token),$(secret WHATSAPP_APP_SECRET whatsapp-app-secret),$(secret SENTRY_DSN sentry-dsn),$(secret METRICS_TOKEN metrics-token)")
# Non-secret settings live in infra/deploy/<env>.env (KEY=value lines, no secrets).
ENV_VARS="APP_ENV=production,LOG_JSON=true,GIT_SHA=${GITHUB_SHA:-$TAG}"
if [ -f "infra/deploy/${ENV}.env" ]; then
  while IFS= read -r line; do
    case "$line" in ''|\#*) continue ;; esac
    ENV_VARS="${ENV_VARS},${line}"
  done < "infra/deploy/${ENV}.env"
fi

common=(--project "$GCP_PROJECT" --region "$GCP_REGION" --service-account "$RUNTIME_SA"
  --add-cloudsql-instances "$CONNECTION" --set-secrets "$SECRETS"
  --labels "app=clientos,env=${ENV}" --quiet)

gcloud run deploy "clientos-${ENV}-api" --image "$BACKEND" --args api "${common[@]}" \
  --set-env-vars "$ENV_VARS" --allow-unauthenticated --port 8000 --cpu 1 --memory 512Mi \
  --min-instances 0 --max-instances 3 --concurrency 40 --timeout 120

# The worker answers Cloud Run's health checks on WORKER_HEALTH_PORT (scripts/run_worker.py);
# it is private, always allocated and exactly one instance (cron jobs must not run twice).
gcloud run deploy "clientos-${ENV}-worker" --image "$BACKEND" --args worker "${common[@]}" \
  --set-env-vars "${ENV_VARS},WORKER_HEALTH_PORT=8000" --no-allow-unauthenticated \
  --port 8000 --cpu 1 --memory 1Gi --min-instances 1 --max-instances 1 --no-cpu-throttling

# Nightly backup (15H): a Cloud Run job on the same image, run by Cloud Scheduler at 02:00 IST.
BUCKET="${GCP_PROJECT}-clientos-${ENV}-backups"
gcloud run jobs deploy "clientos-${ENV}-backup" --image "$BACKEND" --args backup \
  --project "$GCP_PROJECT" --region "$GCP_REGION" --service-account "$RUNTIME_SA" \
  --set-cloudsql-instances "$CONNECTION" --set-secrets "$SECRETS" \
  --set-env-vars "${ENV_VARS},BACKUP_TARGET=gs://${BUCKET}/${ENV}" \
  --cpu 1 --memory 1Gi --task-timeout 3600 --max-retries 1 --quiet
JOB_URI="https://run.googleapis.com/v2/projects/${GCP_PROJECT}/locations/${GCP_REGION}/jobs/clientos-${ENV}-backup:run"
if ! gcloud scheduler jobs describe "clientos-${ENV}-backup" --project "$GCP_PROJECT" --location "$GCP_REGION" >/dev/null 2>&1; then
  gcloud scheduler jobs create http "clientos-${ENV}-backup" --project "$GCP_PROJECT" \
    --location "$GCP_REGION" --schedule "30 20 * * *" --time-zone UTC --uri "$JOB_URI" \
    --http-method POST --oauth-service-account-email "$RUNTIME_SA"
fi

API_URL="$(gcloud run services describe "clientos-${ENV}-api" --project "$GCP_PROJECT" --region "$GCP_REGION" --format 'value(status.url)')"
gcloud run deploy "clientos-${ENV}-web" --image "$FRONTEND" --project "$GCP_PROJECT" \
  --region "$GCP_REGION" --allow-unauthenticated --port 3000 --cpu 1 --memory 512Mi \
  --min-instances 0 --max-instances 3 --set-env-vars "API_URL=${API_BASE_URL:-$API_URL}" \
  --labels "app=clientos,env=${ENV}" --quiet

echo "Deployed ${TAG} to ${ENV}: api=${API_URL}"
