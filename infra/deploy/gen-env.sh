#!/bin/sh
# Writes infra/deploy/.env with random secrets. Never overwrites it.
set -eu
file="$(dirname "$0")/.env"
[ -e "$file" ] && { echo "$file already exists"; exit 0; }
random() { head -c 36 /dev/urandom | base64 | tr -d '\n' | tr '+/' '-_'; }
umask 077
cat > "$file" <<EOF
SITE_HOST=localhost
IMAGE_TAG=local
GLOBIQ_SECRET_KEY=$(random)
GLOBIQ_TENANT_PROOF_KEY=$(random)
DB_ADMIN_PASSWORD=$(random)
DB_RUNTIME_PASSWORD=$(random)
EOF
echo "written: $file"
