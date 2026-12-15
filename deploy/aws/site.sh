#!/bin/bash
# Karim's commands for the AWS site, run on the Mac from the repository root (docs/aws.md walks through them).
#
#   deploy/aws/site.sh secrets         store the OpenAI and Cohere keys (from .env, or asked for) in Parameter Store
#   deploy/aws/site.sh archive         upload the full archive (kept on the server's private disk, never served)
#   deploy/aws/site.sh bundle [VER]    pack the public index on the Mac (or reuse packed VER), upload it, serve it
#   deploy/aws/site.sh images          build both images for the server, push them and make them the ones to run
#   deploy/aws/site.sh restart         make the server fetch and start what was published, and wait for it
#   deploy/aws/site.sh tunnel          open the private site at http://localhost:8080 until Ctrl-C
#   deploy/aws/site.sh status          what is published, and the server's state
#
# The stack is RAG_STACK (default rag-assistant), the AWS profile AWS_PROFILE (default rag-deploy) in eu-north-1;
# the archive and indexes are read from RAG_DATA_DIR (default data/).
# Keys are read without echo and passed to AWS through a file descriptor, so they appear in no command line, file
# or log. Nothing here calls a paid model API.
set -euo pipefail

export AWS_PROFILE=${AWS_PROFILE:-rag-deploy} AWS_REGION=${AWS_REGION:-eu-north-1}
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

has_parameter() {
  aws ssm get-parameter --name "$(output ParameterPrefix)/$1" >/dev/null 2>&1
}

env_value() {  # env_value NAME: NAME's value in the Mac's .env file (quotes removed), or nothing. Never printed.
  local file=${RAG_ENV_FILE:-$data/../.env}
  [ -f "$file" ] || return 0
  sed -n "s/^$1=//p" "$file" | tail -n 1 | sed -e 's/^["'\'']//' -e 's/["'\'']$//'
}

secrets() {  # The OpenAI and Cohere keys from the Mac's .env, or pasted if it has none.
  local key name variable
  for name in openai-api-key cohere-api-key; do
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
  # The bundle first and the manifest last: the server downloads both, and installs only what matches.
  aws s3 cp "$store/$version/bundle.tar" "s3://$(output BucketName)/bundles/$version/bundle.tar"
  aws s3 cp "$store/$version/manifest.json" "s3://$(output BucketName)/bundles/$version/manifest.json"
  printf %s "$version" | put_parameter bundle-version String
  echo "Published bundle $version; run: deploy/aws/site.sh restart"
}

push_image() {  # push_image REPOSITORY_OUTPUT DOCKERFILE TAG PLATFORM, unless the tag is already there.
  local repository=$(output "$1")
  # Tags cannot be overwritten (the registries are immutable), so a commit already pushed is skipped.
  if aws ecr describe-images --repository-name "${repository#*/}" --image-ids "imageTag=$3" >/dev/null 2>&1; then
    echo "${repository#*/}:$3 is already pushed."
    return
  fi
  docker buildx build --platform "$4" -f "$2" -t "$repository:$3" --push .
}

images() {
  local tag platform
  if [ -n "$(git status --porcelain -- api scripts web deploy evals sources.json pyproject.toml uv.lock)" ]; then
    echo "Commit the app's changes first: images are tagged with the commit they are built from." >&2
    exit 1
  fi
  tag=$(git rev-parse --short=12 HEAD)
  platform=$(output Architecture)
  aws ecr get-login-password | docker login --username AWS --password-stdin "$(output ApiRepository | cut -d/ -f1)"
  push_image ApiRepository deploy/api.Dockerfile "$tag" "$platform"
  push_image ProxyRepository deploy/proxy.Dockerfile "$tag" "$platform"
  server_files
  printf %s "$tag" | put_parameter image-tag String
  echo "Published images $tag; run: deploy/aws/site.sh restart"
}

server_files() {  # What the server's start-up service fetches before each start.
  local bucket
  bucket=$(output BucketName)
  aws s3 cp deploy/compose.yaml "s3://$bucket/server/compose.yaml"
  aws s3 cp deploy/aws/server/compose.server.yaml "s3://$bucket/server/compose.server.yaml"
  aws s3 cp deploy/aws/server/start.sh "s3://$bucket/server/start.sh"
}

restart() {
  local server command state
  server=$(output ServerId)
  command=$(aws ssm send-command --instance-ids "$server" --document-name AWS-RunShellScript \
    --comment "Restart the site" --parameters 'commands=["systemctl restart rag-assistant"]' \
    --timeout-seconds 1800 --query Command.CommandId --output text)
  echo "Restarting; loading the index takes several minutes."
  # Polled here: the CLI's own waiter gives up after about 100 seconds.
  for _ in $(seq 120); do
    sleep 15
    state=$(aws ssm get-command-invocation --command-id "$command" --instance-id "$server" \
      --query Status --output text 2>/dev/null || echo Pending)
    case "$state" in Pending|InProgress|Delayed) continue ;; esac
    break
  done
  echo "Restart: $state"
  [ "$state" = Success ] || aws ssm get-command-invocation --command-id "$command" --instance-id "$server" \
    --query StandardErrorContent --output text
}

tunnel() {
  echo "Open http://localhost:8080 in your browser; Ctrl-C closes the tunnel."
  aws ssm start-session --target "$(output ServerId)" --document-name AWS-StartPortForwardingSession \
    --parameters '{"portNumber":["80"],"localPortNumber":["8080"]}'
}

status() {
  local prefix
  prefix=$(output ParameterPrefix)
  for name in image-tag bundle-version; do
    printf '%s: %s\n' "$name" "$(aws ssm get-parameter --name "$prefix/$name" --query Parameter.Value \
      --output text 2>/dev/null || echo 'not published')"
  done
  for name in openai-api-key cohere-api-key visitor-key; do
    printf '%s: %s\n' "$name" "$(has_parameter "$name" && echo stored || echo missing)"
  done
  aws ec2 describe-instances --instance-ids "$(output ServerId)" \
    --query 'Reservations[0].Instances[0].[InstanceType, State.Name]' --output text
}

case "${1:-}" in
  secrets|archive|bundle|images|restart|tunnel|status) load_outputs; "$@" ;;
  *) grep '^#  ' "$0" | cut -c3-; exit 2 ;;
esac
