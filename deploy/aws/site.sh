#!/bin/bash
# Karim's commands for the AWS site, run on the Mac from the repository root (docs/aws.md walks through them).
#
#   deploy/aws/site.sh secrets         store the OpenAI, Cohere and EIA data API keys (from .env, or asked for) and the
#                                      dashboard password (typed) in Parameter Store
#   deploy/aws/site.sh archive         upload the full archive (kept on the server's private disk, never served)
#   deploy/aws/site.sh bundle [VER]    pack the public index on the Mac (or reuse packed VER), upload it, serve it,
#                                      back to the running bundle if the site does not come up healthy on it
#   deploy/aws/site.sh rollback-bundle serve the bundle that ran before the last one (run again to undo)
#   deploy/aws/site.sh images          build both images for the server, push them and make them the ones to run
#   deploy/aws/site.sh restart         make the server fetch and start what was published, and wait for it
#   deploy/aws/site.sh deploy          images and restart, back to the running images if the new ones are unhealthy
#   deploy/aws/site.sh rollback        serve the images that ran before the last deploy (run again to undo)
#   deploy/aws/site.sh chroma          copy the Mac's vector store to the server's data disk once, for the daily run
#   deploy/aws/site.sh daily-run [CAP] [allow-growth]
#                                      run the daily ingestion now, with a spend cap in dollars (default 0.20); the
#                                      parts that need the API pause while it runs. allow-growth lets it pass the growth limits
#   deploy/aws/site.sh daily-test-failure  a run that fails at once, to check the failure email arrives and the
#                                      API comes back on its index (paused for a few minutes); spends nothing
#   deploy/aws/site.sh daily-on        run it every night at 03:30 UTC from now on
#   deploy/aws/site.sh daily-off       stop the nightly run
#   deploy/aws/site.sh explanations-on let the nightly run prepare the Latest changes cards' explanations (paid, at
#                                      most $0.25 per outlook edition); off until this is run
#   deploy/aws/site.sh explanations-off stop preparing them; the rest of the nightly run is unchanged
#   deploy/aws/site.sh news-on         let the nightly run read GDELT's daily files for the weekly news history (free,
#                                      at most 10 files a night), and show the Oil and Gas pages' news meter from it at
#                                      once; off until this is run
#   deploy/aws/site.sh news-off        stop reading them and take the meter down at once; the history file stays
#   deploy/aws/site.sh headlines on|off|status [ID...]
#                                      have the next nightly run read another outlet's headlines for the topic pages, take
#                                      them down at once, or list the outlets with their IDs. None is on to begin with
#   deploy/aws/site.sh briefing-trials-on
#                                      let the nightly run write a briefing (paid, at most $0.10 a night), private on the
#                                      dashboard. While publishing is off the trial ends by itself after ten nights with
#                                      a draft or $1.00; run it again for a new trial. Off until this is run
#   deploy/aws/site.sh briefing-trials-off
#                                      write no more briefings, trial or published; those made stay
#   deploy/aws/site.sh briefings on|off|status
#                                      publish the briefing of each night from now on, or keep them as private trials
#                                      on the dashboard; published ones stay either way. Off to begin with
#   deploy/aws/site.sh briefings show DAY [--version N] | correct DAY --file FILE --note TEXT |
#                                withdraw DAY --reason TEXT | restore DAY --version N
#                                      print a published briefing, publish FILE (show's output, changed) as its next
#                                      version with the note, take it down with the reason, or bring back a version
#   deploy/aws/site.sh series off|on|status [ID...]
#                                      take data series off every page at once, put them back, or list them with their
#                                      IDs; nothing restarts, and the decision holds until it is changed here
#   deploy/aws/site.sh answer remove|add ADDRESS
#                                      take a visitor's answer off the public list and close its link at once, or put it
#                                      back; ADDRESS is its page's, https://.../answers/ID, or just the ID
#   deploy/aws/site.sh news-trial [plan|report]
#                                      the news-attention trial: the request a night sends, or what each night got
#   deploy/aws/site.sh news-trial-on   ask GDELT (free) at 01:30 UTC for seven nights; visitors see nothing of it
#   deploy/aws/site.sh news-trial-off  stop asking; the record stays on the server
#   deploy/aws/site.sh grow-disk       after the stack update that enlarged the data disk, make /data use the space
#   deploy/aws/site.sh tunnel          open the private site at http://localhost:8080 until Ctrl-C
#   deploy/aws/site.sh status          what is published, and the server's state
#
# The stack is RAG_STACK (default rag-assistant), the AWS profile AWS_PROFILE (default rag-deploy) in eu-north-1;
# the archive and indexes are read from RAG_DATA_DIR (default data/).
# Keys are read without echo and passed to AWS through a file descriptor, so they appear in no command line, file
# or log. Only daily-run calls a paid model API (OpenAI embeddings and summaries, under its spend cap).
set -euo pipefail

export AWS_REGION=${AWS_REGION:-eu-north-1}
# GitHub signs in with its own short-lived role (.github/workflows/deploy.yml); the Mac uses its AWS profile.
[ -n "${GITHUB_ACTIONS:-}" ] || export AWS_PROFILE=${AWS_PROFILE:-rag-deploy}
stack=${RAG_STACK:-rag-assistant}
# The archive and indexes live in the main checkout's data/; a worktree has none (RAG_DATA_DIR points at it).
data=${RAG_DATA_DIR:-data}
cd "$(git rev-parse --show-toplevel)"

outputs=""  # The stack's outputs, one "Key Value" per line, read once (load_outputs).
load_outputs() {
  outputs=$(aws cloudformation describe-stacks --stack-name "$stack" \
    --query 'Stacks[0].Outputs[].[OutputKey, OutputValue]' --output text)
}

output() {  # One output of the stack, such as BucketName.
  awk -v key="$1" '$1 == key {print $2}' <<<"$outputs"
}

put_parameter() {  # put_parameter NAME TYPE: the value comes on standard input.
  aws ssm put-parameter --name "$(output ParameterPrefix)/$1" --type "$2" --overwrite \
    --value "file:///dev/stdin" >/dev/null
}

get_parameter() {  # A String parameter's value, or nothing if it was never set. Any other failure is an error.
  local errors status=0
  errors=$(mktemp)
  aws ssm get-parameter --name "$(output ParameterPrefix)/$1" --query Parameter.Value --output text 2>"$errors" ||
    grep -q ParameterNotFound "$errors" || { cat "$errors" >&2; status=1; }
  rm -f "$errors"
  return "$status"
}

has_parameter() {
  aws ssm get-parameter --name "$(output ParameterPrefix)/$1" >/dev/null 2>&1
}

env_value() {  # env_value NAME: NAME's value in the Mac's .env file (quotes removed), or nothing. Never printed.
  local file=${RAG_ENV_FILE:-$data/../.env}
  [ -f "$file" ] || return 0
  sed -n "s/^$1=//p" "$file" | tail -n 1 | sed -e 's/^["'\'']//' -e 's/["'\'']$//'
}

secrets() {  # The OpenAI, Cohere, EIA and BEA keys from the Mac's .env, or pasted if it has none; the dashboard password, typed.
  local key name variable
  for name in openai-api-key cohere-api-key eia-api-key bea-api-key; do
    variable=$(echo "$name" | tr a-z- A-Z_)
    key=$(env_value "$variable")
    if [ -n "$key" ]; then
      echo "Read $variable from .env."
    else
      read -rsp "Paste the value for $name (hidden; Enter keeps the stored one): " key && echo
    fi
    if [ -n "$key" ]; then
      printf %s "$key" | put_parameter "$name" SecureString
      echo "Stored $name."
    elif ! has_parameter "$name"; then
      echo "$name is not stored yet." >&2
    fi
  done
  # Anonymises visitors' addresses. Made once: changing it would make every returning visitor look new.
  if ! has_parameter visitor-key; then
    openssl rand -hex 32 | tr -d '\n' | put_parameter visitor-key SecureString
    echo "Made and stored a visitor key."
  fi
  # The dashboard's password, typed by Karim; the dashboard refuses every request until one is stored.
  read -rsp "Type the dashboard password (hidden; Enter keeps the stored one): " key && echo
  if [ -n "$key" ]; then
    printf %s "$key" | put_parameter dashboard-password SecureString
    echo "Stored dashboard-password."
  elif ! has_parameter dashboard-password; then
    echo "dashboard-password is not stored yet: the dashboard stays locked." >&2
  fi
}

archive() {
  # A consistent copy even if ingestion is writing, taken outside data/.
  local folder
  folder=$(mktemp -d)
  sqlite3 "$data/eia.sqlite3" ".backup '$folder/eia.sqlite3'"
  aws s3 cp "$folder/eia.sqlite3" "s3://$(output BucketName)/archive/eia.sqlite3"
  rm -rf "$folder"
}

bundle() {  # bundle [VERSION]: publish a bundle already packed into the store, or pack a new one.
  local version store
  version=${1:-$(date -u +%Y%m%dT%H%M%SZ)}
  store=${RAG_BUNDLE_STORE:-$HOME/rag-bundles}
  if [ ! -f "$store/$version/manifest.json" ]; then
    # The public index is named after eia-public.sqlite3 (public_index in scripts/retrieval/index.py). Chroma
    # needs OPENAI_API_KEY set to open the collection but makes no call, so any value will do.
    OPENAI_API_KEY=${OPENAI_API_KEY:-not-a-key} uv run python -m scripts.deploy pack \
      --archive "$data/eia-public.sqlite3" --chroma-dir "$data/chroma" \
      --collection article-passages-openai-3-small-v2-public --store "$store" --version "$version"
  fi
  # The bundle first and the manifest last: the server downloads both, and installs only what matches. A failed
  # upload stops here (set -e), before the server is told to serve it.
  aws s3 cp "$store/$version/bundle.tar" "s3://$(output BucketName)/bundles/$version/bundle.tar"
  aws s3 cp "$store/$version/manifest.json" "s3://$(output BucketName)/bundles/$version/manifest.json"
  serve_bundle "$version"
}

# Like a deploy: the API restarts onto the new bundle (the pages stay up meanwhile), and if it never passes its
# health check the bundle that was running, still installed on the server, is served again.
serve_bundle() {
  local version=$1 running previous images
  running=$(get_parameter bundle-version)
  previous=$(get_parameter previous-bundle-version)
  images=$(get_parameter image-tag)
  # The way back first: cut off anywhere after this, a rollback goes back to the bundle now running, and the server,
  # which deletes the others, keeps it.
  [ -z "$running" ] || [ "$running" = "$version" ] || printf %s "$running" | put_parameter previous-bundle-version String
  printf %s "$version" | put_parameter bundle-version String
  if [ -z "$images" ]; then  # The first deploy: the server starts once the images are published.
    echo "Published bundle $version; it is served once the images are published."
    return
  fi
  local code=0
  restart || code=$?
  if [ "$code" = 0 ]; then
    echo "Serving bundle $version."
    return
  fi
  if [ "$code" = 75 ]; then  # Refused during the daily run: published, not served; run bundle VERSION again later.
    name_bundles "$running" "$previous"
    return 1
  fi
  if [ -n "$running" ] && [ "$running" != "$version" ]; then
    echo "The API never became healthy on bundle $version; going back to $running." >&2
    name_bundles "$running" "$previous"
    restart || echo "The API did not start on the previous bundle either; only the pages are up." >&2
  fi
  return 1
}

name_bundles() {  # name_bundles SERVED PREVIOUS: which bundle to serve and which to go back to; an empty one stays.
  [ -z "$1" ] || printf %s "$1" | put_parameter bundle-version String
  [ -z "$2" ] || printf %s "$2" | put_parameter previous-bundle-version String
}

rollback_bundle() {  # Swap the served and previous bundles, so a second rollback undoes the first.
  local running previous
  running=$(get_parameter bundle-version)
  previous=$(get_parameter previous-bundle-version)
  if [ -z "$previous" ] || [ "$previous" = "$running" ]; then echo "No previous bundle is recorded." >&2; return 1; fi
  echo "Rolling the index back from $running to $previous."
  name_bundles "$previous" "$running"
  local code=0
  restart || code=$?
  [ "$code" != 0 ] || return 0
  # Refused during the daily run, or not served: swapped back, as if never asked. Left named, a bundle the server cannot
  # serve would fail every later start, a deploy's and the nightly run's too.
  name_bundles "$running" "$previous"
  if [ "$code" != 75 ]; then
    echo "The site did not come up on bundle $previous; going back to $running." >&2
    restart || echo "The API did not start on $running either; only the pages are up." >&2
  fi
  return "$code"
}

push_image() {  # push_image REPOSITORY_OUTPUT DOCKERFILE TAG PLATFORM, unless the tag is already there.
  local repository=$(output "$1")
  # Tags cannot be overwritten (the registries are immutable), so a commit already pushed is skipped.
  if aws ecr describe-images --repository-name "${repository#*/}" --image-ids "imageTag=$3" >/dev/null 2>&1; then
    echo "${repository#*/}:$3 is already pushed."
    return
  fi
  aws ecr get-login-password | docker login --username AWS --password-stdin "${repository%%/*}" >/dev/null
  docker buildx build --platform "$4" -f "$2" -t "$repository:$3" --push .
}

# What the images are built from (deploy/*.Dockerfile), and the server files: a change anywhere else (evals, docs,
# tests) leaves the site as it is.
SITE_FILES=(api scripts web deploy sources.json pyproject.toml uv.lock
            evals/__init__.py evals/answer_quality/__init__.py evals/answer_quality/files.py)
# The page's own tests, which are in web/ but never in the built page. Only a deploy whose every change is among these
# is skipped; anything not named here (the fixtures, the build's settings) still deploys.
PAGE_TESTS=(':(exclude,glob)web/src/**/*.test.ts' ':(exclude,glob)web/src/**/*.test.tsx'
            ':(exclude)web/src/test-setup.ts' ':(exclude)web/e2e' ':(exclude)web/playwright.config.ts')

images() {
  local tag platform
  if [ -n "$(git status --porcelain -- "${SITE_FILES[@]}")" ]; then
    echo "Commit the app's changes first: images are tagged with the commit they are built from." >&2
    exit 1
  fi
  tag=$(git rev-parse --short=12 HEAD)
  platform=$(output Architecture)
  push_image ApiRepository deploy/api.Dockerfile "$tag" "$platform"
  push_image ProxyRepository deploy/proxy.Dockerfile "$tag" "$platform"
  server_files
  try_images "$tag"
  echo "Published images $tag; run: deploy/aws/site.sh restart"
}

# previous-image-tag names the images a rollback serves. While new ones are tried it reads "TAG new-untried OLDER":
# TAG are the last that worked, OLDER the ones before those. The restart that sees the new ones work makes it "TAG". A
# deploy cut off before that leaves it so: a rollback then goes back one release, not two, and the next deploy does not
# take images nobody saw working for the ones to go back to.
working_images() {  # working_images IMAGE_TAG PREVIOUS_IMAGE_TAG: "TAG OLDER", the last that worked and those before.
  case "$2" in *" new-untried"*) echo "${2/ new-untried/}" ;; *) echo "$1 $2" ;; esac
}

try_images() {  # try_images TAG: name TAG as the images to serve, which the next restart has yet to see working.
  local running previous working older
  running=$(get_parameter image-tag)
  previous=$(get_parameter previous-image-tag)
  read -r working older <<<"$(working_images "$running" "$previous")"
  if [ "$working" = "$1" ]; then  # The same images again: nothing new to try.
    previous=$older
  elif [ -n "$working" ]; then
    previous="$working new-untried${older:+ $older}"
  fi
  [ -z "$previous" ] || printf %s "$previous" | put_parameter previous-image-tag String
  printf %s "$1" | put_parameter image-tag String
}

images_work() {  # The site came up on the images named.
  local previous
  previous=$(get_parameter previous-image-tag) || return 1
  case "$previous" in *" new-untried"*) printf %s "${previous%% *}" | put_parameter previous-image-tag String ;; esac
}

name_images() {  # name_images TAG PREVIOUS: images already published, with their server files, and what a rollback serves.
  printf %s "$1" | put_parameter image-tag String
  [ -z "$2" ] || printf %s "$2" | put_parameter previous-image-tag String
  server_files "$1"
}

server_files() {  # What the server's start-up service fetches before each start, as of commit $1 (default HEAD).
  local bucket ref=${1:-HEAD}
  bucket=$(output BucketName)
  git show "$ref:deploy/compose.yaml" | aws s3 cp - "s3://$bucket/server/compose.yaml"
  local file
  for file in $(git ls-tree --name-only "$ref" deploy/aws/server/); do
    git show "$ref:$file" | aws s3 cp - "s3://$bucket/server/${file##*/}"
  done
}

restart() {
  local server command state
  server=$(output ServerId)
  # The stack's own command, which does nothing but restart the site's service (template: RestartSite).
  command=$(aws ssm send-command --instance-ids "$server" --document-name "$(output RestartDocument)" \
    --comment "Restart the site" --timeout-seconds 1800 --query Command.CommandId --output text) || return 1
  echo "Restarting; loading the index takes several minutes."
  # Polled here: the CLI's own waiter gives up after about 100 seconds.
  # A little longer than the command's own 30 minutes, so it has always ended by the last poll.
  for _ in $(seq 130); do
    sleep "${RAG_POLL_SECONDS:-15}"
    state=$(aws ssm get-command-invocation --command-id "$command" --instance-id "$server" \
      --query Status --output text 2>/dev/null || echo Pending)
    case "$state" in Pending|InProgress|Delayed) continue ;; esac
    break
  done
  echo "Restart: $state"
  if [ "$state" = Success ]; then
    images_work || echo "Could not record that the images work; the next restart tries again." >&2
    return 0
  fi
  # 75: the server refused because the daily run is going; it restarts the site itself when the run ends.
  if [ "$(aws ssm get-command-invocation --command-id "$command" --instance-id "$server" \
      --query ResponseCode --output text 2>/dev/null)" = 75 ]; then
    echo "The daily run is going on the server, so nothing was restarted or changed. The API is back when the run" \
      "ends; try again then." >&2
    return 75
  fi
  aws ssm get-command-invocation --command-id "$command" --instance-id "$server" \
    --query StandardErrorContent --output text
  return 1
}

# The server has room for one copy of the API, so a deploy replaces the running containers: the pages are away for
# seconds, the API until it has loaded the index. If it never passes its health check (start.sh waits up to 20
# minutes), the images and server files that were running are started again and the deploy fails.
deploy() {
  local running previous working older
  running=$(get_parameter image-tag)
  previous=$(get_parameter previous-image-tag)
  read -r working older <<<"$(working_images "$running" "$previous")"
  if [ -n "$running" ] && git cat-file -e "$running^{commit}" 2>/dev/null; then
    # Images whose own deploy was cut off are not skipped: this deploy sees whether they, or this commit's, work.
    if [ "$running" = "$working" ] && git diff --quiet "$running" HEAD -- "${SITE_FILES[@]}" "${PAGE_TESTS[@]}"; then
      echo "Nothing the site runs has changed since $running; not deploying."
      return
    fi
    # Tests for two merges can finish out of order: never replace a newer commit with an older one.
    if [ "$(git rev-parse HEAD)" != "$(git rev-parse "$running^{commit}")" ] &&
      git merge-base --is-ancestor HEAD "$running"; then
      echo "$running is newer than this commit and already served; not deploying."
      return
    fi
  fi
  images
  local code=0
  restart || code=$?
  [ "$code" != 0 ] || return 0
  if [ "$code" = 75 ] && [ -n "$running" ]; then  # Refused during the daily run: put back what was published.
    name_images "$running" "$previous"
    return 1
  fi
  if [ -n "$working" ]; then
    echo "The new images never became healthy; going back to $working." >&2
    name_images "$working" "$older"
    restart || echo "The previous images did not become healthy either; at most the pages are up." >&2
  fi
  return 1
}

rollback() {  # Swap the running and previous images, so a second rollback undoes the first.
  local running previous target older
  running=$(get_parameter image-tag)
  previous=$(get_parameter previous-image-tag)
  read -r target older <<<"$(working_images "$running" "$previous")"
  [ "$target" != "$running" ] || target=$older  # What runs is known to work, so the ones before it.
  if [ -z "$target" ] || [ "$target" = "$running" ]; then echo "No previous images are recorded." >&2; return 1; fi
  echo "Rolling back from $running to $target."
  name_images "$target" "$running"
  local code=0
  restart || code=$?
  # Refused during the daily run: swapped back, as if never asked.
  [ "$code" != 75 ] || name_images "$running" "$previous"
  return "$code"
}

tunnel() {
  echo "Open http://localhost:8080 in your browser; Ctrl-C closes the tunnel."
  aws ssm start-session --target "$(output ServerId)" --document-name AWS-StartPortForwardingSession \
    --parameters '{"portNumber":["80"],"localPortNumber":["8080"]}'
}

status() {
  local prefix
  prefix=$(output ParameterPrefix)
  for name in image-tag previous-image-tag bundle-version previous-bundle-version site-domain; do
    printf '%s: %s\n' "$name" "$(aws ssm get-parameter --name "$prefix/$name" --query Parameter.Value \
      --output text 2>/dev/null || echo 'not published')"
  done
  for name in openai-api-key cohere-api-key eia-api-key bea-api-key visitor-key dashboard-password; do
    printf '%s: %s\n' "$name" "$(has_parameter "$name" && echo stored || echo missing)"
  done
  aws ec2 describe-instances --instance-ids "$(output ServerId)" \
    --query 'Reservations[0].Instances[0].[InstanceType, State.Name]' --output text
}

on_server() {  # on_server DESCRIPTION SCRIPT: run SCRIPT on the server as root with the site's settings, and wait.
  local server command state
  server=$(output ServerId)
  command=$(aws ssm send-command --instance-ids "$server" --document-name AWS-RunShellScript \
    --comment "$1" --timeout-seconds 14400 \
    --parameters "$(python3 -c 'import json, sys; print(json.dumps({"commands": [sys.argv[1]], "executionTimeout": ["14400"]}))' \
      "set -a; . /opt/rag/site.env; set +a; $2")" \
    --query Command.CommandId --output text)
  echo "$1: started on the server."
  for _ in $(seq 1000); do
    sleep "${RAG_POLL_SECONDS:-15}"
    state=$(aws ssm get-command-invocation --command-id "$command" --instance-id "$server" \
      --query Status --output text 2>/dev/null || echo Pending)
    case "$state" in Pending|InProgress|Delayed) continue ;; esac
    break
  done
  aws ssm get-command-invocation --command-id "$command" --instance-id "$server" \
    --query '[StandardOutputContent, StandardErrorContent]' --output text
  echo "$1: $state"
  [ "$state" = Success ]
}

chroma() {  # The Mac's data/chroma, through the bucket (which deletes it after a day) to the server's data disk.
  local bucket
  bucket=$(output BucketName)
  aws s3 sync --only-show-errors --delete "$data/chroma" "s3://$bucket/chroma/"
  on_server "Copy the vector store" "aws s3 sync --only-show-errors --delete s3://\$RAG_BUCKET/chroma/ /data/.chroma.part \
    && chown -R 1000:1000 /data/.chroma.part && rm -rf /data/chroma && mv /data/.chroma.part /data/chroma && du -sh /data/chroma"
  aws s3 rm --only-show-errors --recursive "s3://$bucket/chroma/"
}

daily_run() {  # daily_run [CAP] [allow-growth]: one run now (a backfill may need more than the nightly limits).
  [[ "${1:-0.20}" =~ ^[0-9]+(\.[0-9]+)?$ ]] || { echo "The cap is a number of dollars, such as 1.00." >&2; exit 2; }
  [[ "${2:-}" =~ ^(allow-growth)?$ ]] || { echo "The second argument can only be allow-growth." >&2; exit 2; }
  on_server "Daily run" "INGESTION_DAILY_CAP_USD=${1:-0.20} RAG_DAILY_ALLOW_GROWTH=${2:+on} bash /opt/rag/server/daily.sh"
}

# A cap of zero stops the run before it collects or spends anything, with no report of its own, so daily.sh emails
# its exit status. The API is still stopped and started again, as on a real night.
daily_test_failure() {
  local out
  out=$(on_server "Daily run made to fail" "INGESTION_DAILY_CAP_USD=0 bash /opt/rag/server/daily.sh" 2>&1) || true
  printf '%s\n' "$out"
  if ! grep -q "Set INGESTION_DAILY_CAP_USD" <<<"$out"; then
    echo "The run did not fail the intended way (see above), so this was no test of the email." >&2
    return 1
  fi
  echo "Expected: an email titled 'Daily ingestion stopped without a report', and the site answering again" \
    "(deploy/aws/site.sh status, or the tunnel)."
}

grow_disk() {  # The disk grows within minutes of the stack update; the file system then grows online, site running.
  on_server "Grow the data disk's file system" "xfs_growfs /data >/dev/null && df -h /data"
}

daily_on() {
  on_server "Switch on the nightly run" "cp /opt/rag/server/daily-run.service /opt/rag/server/daily-run.timer \
    /etc/systemd/system/ && systemctl daemon-reload && systemctl enable --now daily-run.timer \
    && systemctl list-timers daily-run.timer --no-pager"
}

daily_off() {
  on_server "Switch off the nightly run" "systemctl disable --now daily-run.timer && rm -f /data/daily-run-ended"
}

briefing_trials() {  # briefing_trials DAY|off: read by the next nightly run (deploy/aws/server/daily.sh)
  printf %s "$1" | put_parameter daily-briefing-trials String
  if [ "$1" = off ]; then
    echo "No briefing is written from the next nightly run on."
  else
    echo "The nightly run writes a private briefing from its next night on, for at most \$0.10 a night. The trial ends by" \
      "itself after ten nights with a draft or \$1.00. Read them on the dashboard."
  fi
}

explanations() {  # explanations on|off: read by the next nightly run (deploy/aws/server/daily.sh)
  printf %s "$1" | put_parameter daily-explanations String
  echo "Prepared explanations are $1 from the next nightly run."
}

news_attention() {  # news_attention on|off: read by the next nightly run (deploy/aws/server/daily.sh)
  printf %s "$1" | put_parameter daily-news-attention String
  echo "The weekly news history is $1 from the next nightly run."
  # The meter's copy of the setting, which every publish reads (scripts/news_attention/meter.py). Should this fail, the
  # next nightly run writes it from the parameter.
  on_server "News meter $1" "bash /opt/rag/server/series.sh news-meter $1"
}

series() {  # series off|on|status [ID...]: see deploy/aws/server/series.sh
  [[ "${1:-}" =~ ^(off|on|status)$ ]] || { echo "Usage: site.sh series off|on|status [ID...]" >&2; exit 2; }
  [[ "$*" =~ ^[A-Za-z0-9_\ ]+$ ]] || { echo "A series ID has only letters, digits and underscores." >&2; exit 2; }
  on_server "Data series $*" "bash /opt/rag/server/series.sh $*"
}

headlines() {  # headlines on|off|status [ID...]: the same script, for the outlets of the headline strip
  [[ "${1:-}" =~ ^(off|on|status)$ ]] || { echo "Usage: site.sh headlines on|off|status [ID...]" >&2; exit 2; }
  [[ "$*" =~ ^[A-Za-z0-9_\ ]+$ ]] || { echo "An outlet ID has only letters, digits and underscores." >&2; exit 2; }
  on_server "Headlines $*" "bash /opt/rag/server/series.sh headlines $*"
}

answer() {  # answer remove|add ADDRESS: the same script, for one shared answer (python -m api.shared)
  local id=${2:-}
  id=${id%%[?#]*}; id=${id%/}; id=${id##*/}  # the ID in https://.../answers/ID, or the ID itself
  [[ $# -eq 2 && "$1" =~ ^(remove|add)$ && "$id" =~ ^[A-Za-z0-9][A-Za-z0-9-]*$ ]] || {
    echo "Usage: site.sh answer remove|add ADDRESS (the answer's page, https://.../answers/ID, or just its ID)" >&2; exit 2; }
  on_server "Answer $id: $1" "bash /opt/rag/server/series.sh answer $1 $id"
}

briefings_usage() {
  echo "Usage: site.sh briefings on|off|status, or show DAY [--version N], correct DAY --file FILE --note TEXT," \
    "withdraw DAY --reason TEXT, restore DAY --version N (DAY as YYYY-MM-DD)" >&2
  exit 2
}

encoded() {  # encoded TEXT: TEXT as the server's shell rebuilds it, so nothing in it can run there
  printf '"$(printf %%s %s | base64 -d)"' "$(printf %s "$1" | base64 | tr -d '\n')"
}

briefings() {  # the same script, for the daily briefing: its publishing setting, and correcting a published one
  local state=${1:-} day=${2:-} script=/opt/rag/server/series.sh
  case "$state" in
    on|off|status) [[ $# -eq 1 ]] || briefings_usage
      on_server "Briefings $state" "bash $script briefings $state"; return ;;
    show|correct|withdraw|restore) [[ "$day" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || briefings_usage ;;
    *) briefings_usage ;;
  esac
  shift 2
  local file="" note="" reason="" number=""
  while [ $# -gt 0 ]; do
    [ $# -ge 2 ] || briefings_usage
    case "$1" in
      --file) file=$2 ;; --note) note=$2 ;; --reason) reason=$2 ;;
      --version) [[ "$2" =~ ^[1-9][0-9]*$ ]] || briefings_usage; number=$2 ;;
      *) briefings_usage ;;
    esac
    shift 2
  done
  case "$state" in
    show) on_server "Briefing $day" "bash $script briefings show $day${number:+ --version $number}" ;;
    restore) [ -n "$number" ] || briefings_usage
      on_server "Restore the briefing of $day" "bash $script briefings restore $day --version $number" ;;
    withdraw) [ -n "$reason" ] || briefings_usage
      on_server "Withdraw the briefing of $day" "bash $script briefings withdraw $day --reason $(encoded "$reason")" ;;
    correct) [ -n "$note" ] && [ -f "$file" ] || briefings_usage
      # Through the bucket into the private briefing store, where it stays as the record of what was changed. It goes
      # under backups/, the one prefix the server may read that the Mac writes and the bucket empties after 7 days
      # (template.yaml), so the server copies it without needing a right to delete.
      local name bucket
      name="$day-$(date -u +%Y%m%dT%H%M%SZ).json"
      bucket=$(output BucketName)
      aws s3 cp "$file" "s3://$bucket/backups/briefing-corrections/$name"
      on_server "Correct the briefing of $day" "mkdir -p /data/archive/briefings/corrections \
        && aws s3 cp --only-show-errors s3://\$RAG_BUCKET/backups/briefing-corrections/$name /data/archive/briefings/corrections/$name \
        && chown -R 1000:1000 /data/archive/briefings/corrections \
        && bash $script briefings correct $day --file /srv/rag/archive/briefings/corrections/$name --note $(encoded "$note")" ;;
  esac
}

news_trial() {  # news_trial [plan|report]: neither asks GDELT anything.
  [[ "${1:-report}" =~ ^(plan|report)$ ]] || { echo "Choose plan or report." >&2; exit 2; }
  on_server "News-attention trial" "bash /opt/rag/server/news-trial.sh ${1:-report}"
}

news_trial_on() {
  on_server "Switch on the news-attention trial" "cp /opt/rag/server/news-trial.service \
    /opt/rag/server/news-trial.timer /etc/systemd/system/ && systemctl daemon-reload \
    && systemctl enable --now news-trial.timer && systemctl list-timers news-trial.timer --no-pager"
}

news_trial_off() {
  on_server "Switch off the news-attention trial" "systemctl disable --now news-trial.timer \
    && systemctl stop news-trial.service"
}

case "${1:-}" in
  secrets|archive|bundle|images|restart|deploy|rollback|tunnel|status) load_outputs; "$@" ;;
  rollback-bundle) load_outputs; rollback_bundle ;;
  chroma) load_outputs; chroma ;;
  daily-run) load_outputs; shift; daily_run "$@" ;;
  daily-test-failure) load_outputs; daily_test_failure ;;
  series) load_outputs; shift; series "$@" ;;
  headlines) load_outputs; shift; headlines "$@" ;;
  briefings) load_outputs; shift; briefings "$@" ;;
  answer) load_outputs; shift; answer "$@" ;;
  grow-disk) load_outputs; grow_disk ;;
  daily-on) load_outputs; daily_on ;;
  daily-off) load_outputs; daily_off ;;
  news-trial) load_outputs; news_trial "${2:-}" ;;
  news-trial-on) load_outputs; news_trial_on ;;
  news-trial-off) load_outputs; news_trial_off ;;
  explanations-on) load_outputs; explanations on ;;
  explanations-off) load_outputs; explanations off ;;
  briefing-trials-on) load_outputs; briefing_trials "$(date -u +%F)" ;;
  briefing-trials-off) load_outputs; briefing_trials off ;;
  news-on) load_outputs; news_attention on ;;
  news-off) load_outputs; news_attention off ;;
  *) grep '^#  ' "$0" | cut -c3-; exit 2 ;;
esac
