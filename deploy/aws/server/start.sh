#!/bin/bash
# Starts the site on the server, at every boot and after every deploy (the rag-assistant service runs it).
# It reads which images and which index bundle to serve from Parameter Store, fetches what is missing, and starts
# the containers: the web server first, which needs no API to serve the pages, then the API. It fails, and the service
# retries it, until the images, the bundle and the keys are published.
# The keys go from Parameter Store into the containers' environment only: nothing here prints or writes them.
set -euo pipefail

: "${RAG_BUCKET:?} ${RAG_PARAMETERS:?} ${RAG_API_REPOSITORY:?} ${RAG_PROXY_REPOSITORY:?}"
here=$(cd "$(dirname "$0")" && pwd)
data=${RAG_SITE_DATA:-/data}  # the data disk; elsewhere only in tests (tests/test_aws_start.py)

# Not beside the daily run, which stopped the API to have the memory: the service retries this start every two
# minutes, and the run restarts the site itself when it ends.
if bash "$here/daily-running.sh" --not-restarting; then
  echo "The daily run is going; the site starts again when it ends." >&2
  exit 1
fi
# This release's files, every one. The service's own sync, before this script, passes over a file as long as the one
# already here even when the bucket's is newer, so a change of the same length, or its rollback, would never arrive.
# --exact-timestamps fetches those too. It is here because the service is written only when the server is made. The
# script then starts again, as this release has it.
if [ -z "${RAG_SERVER_FILES_CURRENT:-}" ]; then
  aws s3 sync --delete --exact-timestamps --only-show-errors "s3://$RAG_BUCKET/server/" "$here/"
  RAG_SERVER_FILES_CURRENT=yes exec bash "$here/start.sh"
fi
# What a nightly run killed outright left behind: the web server would go on calling the site paused (daily.sh).
bash "$here/daily-running.sh" || rm -f "$data/public/paused"

# The server's timers (rag-*.timer beside this script: the health heartbeat among them) are installed first, so they run
# however far this script gets; the heartbeat reports only while the site answers.
cp "$here"/rag-*.service "$here"/rag-*.timer /etc/systemd/system/
# The nightly run's own are switched on by hand (site.sh daily-on); once they are installed, a deploy keeps them current.
if systemctl cat daily-run.timer >/dev/null 2>&1; then
  cp "$here"/daily-run.service "$here"/daily-run.timer /etc/systemd/system/
fi
systemctl daemon-reload
for timer in "$here"/rag-*.timer; do systemctl enable --now "$(basename "$timer")"; done

# No SSH: the server is reached through Session Manager, so a login port would only be shut by the firewall.
# Masked rather than disabled, so a system update cannot start it again.
systemctl mask --now sshd.service

parameter() {  # The value of one parameter under the prefix; SecureStrings are decrypted.
  aws ssm get-parameter --name "$RAG_PARAMETERS/$1" --with-decryption --query Parameter.Value --output text
}

image_tag=$(parameter image-tag)
# A nightly run killed after its switch could not record the bundle it switched to; it is recorded here.
bash "$here/record-bundle.sh" "$data"
bundle_version=$(parameter bundle-version)
OPENAI_API_KEY=$(parameter openai-api-key)
COHERE_API_KEY=$(parameter cohere-api-key)
RAG_API_VISITOR_KEY=$(parameter visitor-key)
export OPENAI_API_KEY COHERE_API_KEY RAG_API_VISITOR_KEY
# The dashboard's password (site.sh secrets), optional: without it the site still starts and the dashboard refuses
# every request. get-parameters answers a missing name with no value instead of an error, read here as empty.
RAG_API_DASHBOARD_PASSWORD=$(aws ssm get-parameters --names "$RAG_PARAMETERS/dashboard-password" --with-decryption \
  --query "Parameters[0].Value || ''" --output text)
export RAG_API_DASHBOARD_PASSWORD
export RAG_DATA=$data RAG_PUBLIC=$data/public
export RAG_API_IMAGE="$RAG_API_REPOSITORY:$image_tag"
export RAG_PROXY_IMAGE="$RAG_PROXY_REPOSITORY:$image_tag"
export COMPOSE_FILE="$here/compose.yaml:$here/compose.server.yaml"

# The site's domain, if the stack has one (template parameter SiteDomain); none keeps it private on plain HTTP.
# The proxy gets and renews a certificate for it, and the heartbeat checks the site under that name.
# get-parameters (plural) answers a missing name with no value instead of an error, so a failed call still stops here.
domain=$(aws ssm get-parameters --names "$RAG_PARAMETERS/site-domain" --query 'Parameters[0].Value' --output text)
[ "$domain" != None ] || domain=
printf '%s\n' "$domain" > "${RAG_SITE_DOMAIN_FILE:-/opt/rag/site-domain}"
export SITE_ADDRESS=${domain:-:80}

# The data disk's folders belong to the app's user (uid 1000 in the API image).
install -d -o 1000 -g 1000 "$data/index" "$data/archive" "$data/runs" "$data/store" "$data/public"

# The full archive, which lookups by reference read and which is never served whole. A new data disk gets the newest
# night's copy (daily.sh), since the server's archive has been the only full one since the first run; before that run
# there is only the copy uploaded from the Mac (site.sh archive). A listing that fails stops the start rather than
# passing for "no copies", which would bring back the old one.
if [ ! -s "$data/archive/eia.sqlite3" ]; then
  copy=$(aws s3api list-objects-v2 --bucket "$RAG_BUCKET" --prefix backups/ \
    --query "sort(Contents[?ends_with(Key, '/eia.sqlite3')].Key || \`[]\`) | [-1]" --output text)
  [ -n "$copy" ] && [ "$copy" != None ] || copy=archive/eia.sqlite3
  echo "No archive on the data disk: fetching $copy."
  aws s3 cp --only-show-errors "s3://$RAG_BUCKET/$copy" "$data/archive/.eia.sqlite3.part"
  chown 1000:1000 "$data/archive/.eia.sqlite3.part"
  mv "$data/archive/.eia.sqlite3.part" "$data/archive/eia.sqlite3"
fi

registry=${RAG_API_REPOSITORY%%/*}
aws ecr get-login-password | docker login --username AWS --password-stdin "$registry" >/dev/null
docker compose pull --quiet api proxy

# The index bundle: downloaded into a hidden folder (the bundle store lists only finished ones), then installed,
# which checks it against its manifest before serving it. An installed one is switched to without downloading.
current=$(basename "$(readlink "$data/index/current" 2>/dev/null || echo none)")
recreate_api=
# The switch and the install would publish the pages' files too (RAG_API_PUBLIC_DIR); the step below does it once for
# every start, and a copy that fails there does not undo the switch.
if [ "$current" != "$bundle_version" ]; then
  if [ -d "$data/index/bundles/$bundle_version" ]; then
    docker compose run --rm --no-deps -e RAG_API_PUBLIC_DIR= api python -m scripts.deploy switch "$bundle_version" --root /srv/rag/index
  else
    # What an install stopped part-way left behind, each about the size of a bundle on a 20 GB disk.
    rm -rf "${data:?}"/index/.incoming-* "${data:?}/store/$bundle_version"
    download="$data/store/.download-$bundle_version"
    rm -rf "$download" && install -d -o 1000 -g 1000 "$download"
    aws s3 cp --only-show-errors "s3://$RAG_BUCKET/bundles/$bundle_version/bundle.tar" "$download/bundle.tar"
    aws s3 cp --only-show-errors "s3://$RAG_BUCKET/bundles/$bundle_version/manifest.json" "$download/manifest.json"
    chown -R 1000:1000 "$download"
    mv "$download" "$data/store/$bundle_version"
    # Installing unpacks and checks the whole bundle. Beside a running API, which holds its index in memory, a 2 GB
    # server runs out of memory (seen 2026-12-15), so the API stops first; it was about to restart onto the new
    # bundle anyway.
    docker compose stop api
    docker compose run --rm --no-deps -e RAG_API_PUBLIC_DIR= api \
      python -m scripts.deploy install "$bundle_version" --store /srv/rag/store --root /srv/rag/index
    rm -rf "${data:?}/store/$bundle_version"
  fi
  # A running API keeps the bundle it opened, so it restarts onto the new one.
  recreate_api=yes
fi

# The pages' files, from the bundle now chosen to where the web server reads them: also what finishes the job of a
# nightly run killed between its switch and the end of its own copy. A copy that fails leaves the earlier publication
# there, so it does not keep the site from starting; with none there, the start fails.
docker compose run --rm --no-deps api python -m scripts.deploy publish --root /srv/rag/index --public /srv/public \
  || { echo "Could not publish the pages' files of $bundle_version; any earlier ones keep serving." >&2
       [ -s "$data/public/forecasts/current.json" ]; }

# The web server on its own, so the pages are up whatever becomes of the API. One that is already running is replaced
# only by new images or settings, which takes seconds. If it does not start, the API still does before this fails: a
# retry finds the bundle already switched, and would leave an API that is still on the old one as it is.
web_server=up
docker compose up --detach --wait --wait-timeout 60 proxy || web_server=down
# Healthy only once the index has loaded; loading takes minutes, so the wait is long.
docker compose up --detach --wait --wait-timeout 1200 ${recreate_api:+--force-recreate} api
[ "$web_server" = up ] || { echo "The web server did not start, so no page is served." >&2; exit 1; }
# Only the bundle served and the one site.sh rollback-bundle would serve stay. The disk's own previous one can be another
# (a new bundle that failed and was undone), and one the nightly run built is not in the bucket to be fetched again.
if rollback_to=$(aws ssm get-parameters --names "$RAG_PARAMETERS/previous-bundle-version" \
    --query "Parameters[0].Value || ''" --output text); then
  docker compose exec -T api python -m scripts.deploy prune --root /srv/rag/index ${rollback_to:+--rollback-to "$rollback_to"}
else
  echo "Could not read which bundle a rollback would serve, so no bundle was deleted; the next start does it." >&2
fi
# Only the running images and the ones a rollback would start stay: each deploy adds about 1.2 GB to a 16 GB disk.
# The registry keeps the last 10 versions, so an image removed here is pulled again if it is ever needed.
previous_tag=$(parameter previous-image-tag 2>/dev/null || true)
previous_tag=${previous_tag%% *}  # while new images are tried, more follows the tag (site.sh)
for repository in "$RAG_API_REPOSITORY" "$RAG_PROXY_REPOSITORY"; do
  for tag in $(docker images --format '{{.Tag}}' "$repository"); do
    [ "$tag" = "$image_tag" ] || [ "$tag" = "$previous_tag" ] || docker rmi "$repository:$tag" >/dev/null || true
  done
done
docker image prune --force >/dev/null
echo "Serving images $image_tag with index bundle $bundle_version."
