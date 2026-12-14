# Running the site on AWS

This guide takes the site from your Mac to one private server on AWS. Only you can reach it, through a tunnel from your Mac. Each step says whether you do it or the code does. Nothing here calls a paid model API, except that answering questions on the finished site does, like on the Mac.

## What gets built, and why

The template `deploy/aws/template.yaml` describes every AWS piece, and CloudFormation creates them all together as one *stack*. Deleting the stack removes them again, except the data disk and the bucket, which are kept on purpose (see the end).

| Piece | AWS name | What it does |
| --- | --- | --- |
| Server | EC2 instance | A rented Linux computer. It runs the same two containers as `deploy/compose.yaml` on the Mac: Caddy serves the page and the API answers. |
| System disk | EBS volume, 20 GB | Linux, Docker and the app images. It can be thrown away and rebuilt. |
| Data disk | EBS volume, 30 GB | The index bundles, the full archive (needed for lookups and later for daily ingestion, never served whole), and visitors' saved runs and feedback. It is separate so that the server can be replaced without losing them. |
| Network | VPC, subnet, internet gateway | A private network for the server, with a route out to the internet. |
| Firewall | Security group | It lets **nothing in**: no web port and no SSH port. The server can still connect out to OpenAI, Cohere and AWS. |
| Public address | Public IPv4 | The server's address for connecting out. Nothing can come in through it, because of the firewall. |
| Tunnel | Systems Manager Session Manager | `deploy/aws/site.sh tunnel` forwards `localhost:8080` on your Mac to the server over AWS's own connection. This is also how the server is administered, so there are no SSH keys to lose. |
| Keys | Systems Manager Parameter Store | The OpenAI, Cohere and visitor keys, stored encrypted under `/rag-assistant/`. You enter them with `deploy/aws/site.sh secrets`, not through the template, because CloudFormation cannot create encrypted parameters and anything in a template is readable by anyone who can see the stack. The server reads them at start. They are never in the repo, the template, the images or the logs. |
| Server permissions | IAM role | The server may read its own bucket folders, its own images and its own parameters, and nothing else. |
| Image registries | ECR, two repositories | The built API and proxy images, tagged with the commit they came from. Only the last 10 are kept. |
| Bucket | S3 | Private files: index bundles (`bundles/VERSION/`), the archive (`archive/`) and the server's start-up files (`server/`). It is encrypted, versioned and accepts HTTPS only. |

**How the server starts.** On its first boot the server installs Docker, formats and mounts the data disk, and installs a service called `rag-assistant`. At every boot that service fetches `server/` from the bucket and runs `deploy/aws/server/start.sh`. The script reads which image tag and which index bundle to serve from Parameter Store, fetches anything missing, installs the bundle (which is checked against its manifest first), and starts the containers. Until the start-up files, the images, the bundle and the keys are all published, it fails and the service retries every two minutes, so the server comes up on its own once the last of the steps below is done.

## Cost

Prices are AWS's on-demand list prices for Stockholm (eu-north-1), read from the AWS Price List on 2026-12-14. A month is 730 hours.

| Piece | Monthly (USD) |
| --- | --- |
| Server, t4g.medium (2 vCPU, 4 GB, ARM), $0.0344 an hour | 25.11 |
| Disks, 20 + 30 GB gp3 at $0.0836 per GB | 4.18 |
| Public IPv4 address, $0.005 an hour | 3.65 |
| Bucket (about 8 GB: two bundles and the archive) | about 0.20 |
| Image registries (about 2 GB) | about 0.20 |
| Parameter Store (standard parameters), Session Manager, CloudFormation | 0 |
| **AWS total** | **about 33** |

The model APIs come on top of this. The site stops answering for the day once visitors' calls reach the daily cap (`RAG_API_SPEND_CAP_USD`, $2), so the API cost is at most about $60 a month and in practice much less. Your project's $100 Free plan credit pays the AWS part for roughly the first three months. Data sent out to the internet is free up to 100 GB a month.

Other sizes: t3.medium (Intel, 4 GB) costs $0.0432 an hour, $31.54 a month. c7i-flex.large (Intel, 4 GB, on the Free plan's list) costs $0.0908 an hour, $66.26 a month. The app needs about 2 GB of memory (measured, `docs/usage.md`), so 2 GB sizes are too small.

## Your steps before the first deploy

You already have the AWS account (a project in the new AWS experience) and the `rag-deploy` profile on the Mac. Approving GitHub's access to AWS comes later, with automatic deploys.

1. **Check the Region.** In AWS Settings, open View all projects > Overview > Additional Info > Region. It should say Stockholm (eu-north-1).
2. **Add a budget alert.** In the AWS Billing and Cost Management console, open Budgets > Create budget and use the monthly cost budget template. Set it to $40 and enter your email. AWS then emails you at 85% and 100% of the amount, and if the forecast goes over. The first two budgets are free.
3. **Install the Session Manager plugin** for the AWS CLI, which the tunnel needs:
   ```bash
   brew install --cask session-manager-plugin
   ```
4. **Sign in** if the CLI session has expired:
   ```bash
   aws login --profile rag-deploy
   ```

## First deploy

All commands run from the repository root on the Mac.

1. **Create the stack** (about 5 minutes). It needs `CAPABILITY_IAM`, because it creates the server's role.
   ```bash
   aws cloudformation deploy --profile rag-deploy --region eu-north-1 --stack-name rag-assistant --template-file deploy/aws/template.yaml --capabilities CAPABILITY_IAM
   ```
2. **Store the keys.** The script asks for the OpenAI and Cohere keys without showing what you type, and makes the visitor key itself.
   ```bash
   deploy/aws/site.sh secrets
   ```
3. **Upload the archive** (about 434 MB):
   ```bash
   deploy/aws/site.sh archive
   ```
4. **Publish the public index bundle.** This packs and checks the bundle on the Mac (it takes several minutes and a few GB in `~/rag-bundles`), uploads it and marks it as the one to serve.
   ```bash
   deploy/aws/site.sh bundle
   ```
5. **Publish the images.** This builds both images for the server's chip, pushes them and marks them as the ones to run. Commit first, because the images are tagged with the commit.
   ```bash
   deploy/aws/site.sh images
   ```
6. **Start it.** The server retries on its own every two minutes, but this starts it now and waits. Loading the index takes about 6 minutes.
   ```bash
   deploy/aws/site.sh restart
   ```
7. **Open the site.** Keep this running and open http://localhost:8080.
   ```bash
   deploy/aws/site.sh tunnel
   ```

`deploy/aws/site.sh status` shows the published image and bundle, whether each key is stored (never its value), and whether the server is running.

## Checks after the first deploy

- The page opens through the tunnel and a question is answered end to end.
- Nothing answers from the internet: the security group has no inbound rule (`aws ec2 describe-security-groups`), so the server's public address answers on no port.
- Keys are absent from the repo, the images (`docker history`, `docker inspect`) and the container logs (`docker compose logs` on the server, through `aws ssm start-session`).
- The served index is the bundle (`python -m scripts.deploy status --root /srv/rag/index` in the API container), with no Bank of England passages; the archive sits on the private disk and is only read by lookups that refuse non-public publishers.

## Stopping and deleting

- To pause the server bill, stop the instance in the EC2 console. You still pay for the disks while it is stopped (about $4 a month). The address is given back on stop and a new one is assigned on start, which does not matter here because nothing connects to it.
- Deleting the stack removes everything except the data disk and the bucket, which are kept because the disk holds the only copy of visitors' runs and feedback. Delete those two by hand only when you are sure you no longer need them.
