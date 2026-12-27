# Running the site on AWS

This guide takes the site from your Mac to one private server on AWS. Only you can reach it, through a tunnel from your Mac. Each step says whether you do it or the code does. Nothing here calls a paid model API, except that answering questions on the finished site does, like on the Mac.

## What gets built, and why

The template `deploy/aws/template.yaml` describes every AWS piece, and CloudFormation creates them all together as one *stack*. Deleting the stack removes them again, except the data disk and the bucket, which are kept on purpose (see the end).

| Piece | AWS name | What it does |
| --- | --- | --- |
| Server | EC2 instance | A rented Linux computer. It runs the same two containers as `deploy/compose.yaml` on the Mac: Caddy serves the page and the API answers. |
| System disk | EBS volume, 16 GB | Linux, Docker, the app images and a 2 GB swap file (memory overflow on disk). It can be thrown away and rebuilt. |
| Data disk | EBS volume, 40 GB | The index bundles, the full archive (needed for lookups and later for daily ingestion, never served whole), and visitors' saved runs and feedback. It is separate so that the server can be replaced without losing them. |
| Network | VPC, subnet, internet gateway | A private network for the server, with a route out to the internet. |
| Firewall | Security group | While the site is private it lets **nothing in**: no web port and no SSH port. The server can still connect out to OpenAI, Cohere and AWS. Only setting a domain (see "Going public") opens the two web ports, 80 and 443; SSH is never opened. |
| Public address | Public IPv4 | The server's address for connecting out. Nothing can come in through it, because of the firewall. It changes each time the server is stopped and started; with a domain it is replaced by a fixed one (an *Elastic IP*), so the domain keeps pointing at the server. |
| Tunnel | Systems Manager Session Manager | `deploy/aws/site.sh tunnel` forwards `localhost:8080` on your Mac to the server over AWS's own connection. This is also how the server is administered, so there are no SSH keys to lose; the start script switches the server's SSH service off. |
| Keys | Systems Manager Parameter Store | The OpenAI, Cohere, EIA data API and visitor keys and the dashboard password, stored encrypted under `/rag-assistant/`. You enter them with `deploy/aws/site.sh secrets`, not through the template, because CloudFormation cannot create encrypted parameters and anything in a template is readable by anyone who can see the stack. The server reads them at start. They are never in the repo, the template, the images or the logs. |
| Server permissions | IAM role | The server may read its own bucket folders, its own images and its own parameters, write its daily backups into the bucket's `backups/` folder, and report its health and backups to CloudWatch, and nothing else. |
| Image registries | ECR, two repositories | The built API and proxy images, tagged with the commit they came from. Only the last 10 are kept. |
| GitHub sign-in | IAM OIDC provider | Lets AWS accept the short-lived token GitHub hands each workflow run, so no AWS key is stored in GitHub. |
| Deploy permissions | IAM role `DeployRole` | What a deploy from GitHub may do: only runs on `main` of this repository may take it, and it can push images, upload the server's start-up files, set which images run and restart the site. It cannot read the keys, the bundles or the archive. |
| Restart command | Systems Manager document `RestartSite` | The one command a deploy may send the server: restart the site's service. Without it, a deploy could run any command on the server. |
| Heartbeat | systemd timer on the server | Every minute it asks, through the proxy, for the home page, a data file and the API's health check (during the nightly run, not the last), looks whether the data disk has room to save a question, and, if all is well, counts one healthy minute in CloudWatch (`deploy/aws/server/heartbeat.sh`). |
| Disk watch | systemd timer on the server | Every ten minutes it looks at the room left on both disks and emails you, at most once a day for each, before a disk is full (`deploy/aws/server/disk-watch.sh`; [what it means](#when-a-disk-is-getting-full)). |
| Daily backup | systemd timer on the server | At 03:00 UTC it copies visitors' saved runs and feedback, and the question log, into the bucket as `backups/DAY/runs.tar.gz` (`deploy/aws/server/backup.sh`), the published briefings as `backups/DAY/briefings.tar.gz`, and apart from them the private briefing store (trials, night lists, research runs, spend and marks, in `archive/briefings/`) as `backups/DAY/briefing-trials.tar.gz`. The bucket deletes them after 7 days: each already holds up to 90 days of questions, so nothing outlives the 90-day retention rule by more than a week. |
| Alarms | CloudWatch alarms `SiteDown`, `BackupMissing` and `ServerFailing` | `SiteDown` goes off when no healthy minute has arrived for 10 minutes: a stopped container, a stopped proxy and a dead server all look the same, because each sends nothing. `BackupMissing` goes off when no backup has arrived for 26 hours. `ServerFailing` goes off when AWS's own checks of the machine fail (a hung server or failing hardware). |
| Alert email | SNS topic `Alerts` | Emails you when an alarm goes off and again when it clears. |
| Bucket | S3 | Private files: index bundles (`bundles/VERSION/`), the archive (`archive/`), the server's start-up files (`server/`) and the daily backups (`backups/`). It is encrypted, versioned and accepts HTTPS only. |

**How the server starts.** On its first boot the server installs Docker, formats and mounts the data disk, and installs a service called `rag-assistant`. At every boot that service fetches `server/` from the bucket and runs `deploy/aws/server/start.sh`. The script reads which image tag and which index bundle to serve from Parameter Store, fetches anything missing, installs the bundle (which is checked against its manifest first), copies the pages' data files to where the web server reads them, and starts the web server and then the API. The web server does not wait for the API, so the pages are up even if the API never starts. Until the start-up files, the images, the bundle and the keys are all published, it fails and the service retries every two minutes, so the server comes up on its own once the last of the steps below is done.

## Cost

Prices are AWS's on-demand list prices for Stockholm (eu-north-1), read from the AWS Price List on 2026-12-14. A month is 730 hours.

| Piece | Monthly (USD) |
| --- | --- |
| Server, t4g.small (2 vCPU, 2 GB, ARM, on the Free plan's list), $0.0172 an hour | 12.56 |
| Disks, 16 + 40 GB gp3 at $0.0836 per GB | 4.68 |
| Public IPv4 address, $0.005 an hour | 3.65 |
| Bucket (about 8 GB: two bundles and the archive) | about 0.20 |
| Image registries (about 2 GB) | about 0.20 |
| Parameter Store (standard parameters), Session Manager, CloudFormation, the GitHub sign-in and deploy role | 0 |
| Three alarms, two custom metrics, the alarm and warning emails and about 44,000 metric reports a month (inside the always-free 10 alarms, 10 metrics, 1,000 emails and 1 million requests) | 0 |
| Backups, a few MB a day kept 7 days | under 0.01 |
| Once public: the fixed address replaces the changing one at the same price while the server runs (about $3.65 a month while it is stopped); the two web ports and the certificate are free | 0 more while the server runs |
| **AWS total** | **about 21** |

The model APIs come on top of this. The site stops answering for the day once visitors' calls reach the daily cap (`RAG_API_SPEND_CAP_USD`, $2), so the API cost is at most about $60 a month and in practice much less. On the Free plan nothing is billed: AWS charges are taken from the $100 credit, which lasts about five months at this rate. The Free plan ends after six months (June 2027) or when the credit is used up, whichever comes first; AWS then suspends the account, and the site with it, until you upgrade to the paid plan, which keeps any credit left. Data sent out to the internet is free up to 100 GB a month.

Sizes on the Free plan's list in Stockholm: t4g.micro and t3.micro (1 GB, too small), t4g.small (chosen), t3.small (Intel, 2 GB, $0.0216 an hour, $15.77 a month), c7i-flex.large (Intel, 4 GB, $0.0908 an hour, $66.26 a month) and m7i-flex.large (8 GB). The API holds about 1.75 GB once the index is loaded (`docs/usage.md`), so 2 GB is tight; the swap file is the cushion. Measured on the Mac on 2026-12-14 with the real bundle (217,504 passages) in a container capped at 1.4 GB, about what a t4g.small leaves after Linux and Docker: the API loaded and passed its health check in about a minute, using some swap, and 30 vector searches took a median of 37 ms (worst 1.2 s, the first). Memory during paid runs was not measured. If it proves too small, change `InstanceType` to c7i-flex.large and update the stack (the data disk is kept).

## Your steps before the first deploy

You already have the AWS account (a project in the new AWS experience) and the `rag-deploy` profile on the Mac. Approving GitHub's access to AWS comes later, with automatic deploys.

1. **Check the Region.** In AWS Settings, open View all projects > Overview > Additional Info > Region. It should say Stockholm (eu-north-1).
2. **Add a budget alert.** In the AWS Billing and Cost Management console, open Budgets > Create budget and use the monthly cost budget template. Set it to $25 and enter your email. AWS then emails you at 85% and 100% of the amount, and if the forecast goes over. The first two budgets are free.
3. **Install the Session Manager plugin** for the AWS CLI, which the tunnel needs:
   ```bash
   brew install --cask session-manager-plugin
   ```
4. **Sign in** if the CLI session has expired:
   ```bash
   aws login --profile rag-deploy
   ```

## First deploy

All commands run from the repository root on the Mac. In a worktree (a second checkout of the repo, such as `~/RAG_project-aws03`), point the scripts at the main checkout's data first, because only that checkout has `data/`:

```bash
export RAG_DATA_DIR=~/RAG_project/data
```

1. **Create the stack** (about 5 minutes). It needs `CAPABILITY_IAM`, because it creates the server's role. While it runs, open the CloudFormation console in Stockholm, choose the `rag-assistant` stack and its Events tab: each piece appears as it is created, and a failure names the piece and the reason. The Resources tab then lists everything it made, and the Outputs tab the names the scripts below read.
   ```bash
   aws cloudformation deploy --profile rag-deploy --region eu-north-1 --stack-name rag-assistant --template-file deploy/aws/template.yaml --capabilities CAPABILITY_IAM
   ```
2. **Store the keys.** The script reads the OpenAI, Cohere and EIA data API keys from the main checkout's `.env` (or asks for them, without showing what you type, if it has none), stores them encrypted in Parameter Store, and makes the visitor key itself. Then it asks for the dashboard password (hidden; press Enter to keep the stored one); until one is stored the dashboard refuses every request. A new password reaches the site at its next restart (`deploy/aws/site.sh restart`). Keys are not built into the image: anyone who can pull an image can read every file in it, and an image cannot change its keys without a rebuild.
   ```bash
   deploy/aws/site.sh secrets
   ```
3. **Upload the archive** (about 434 MB):
   ```bash
   deploy/aws/site.sh archive
   ```
4. **Publish the public index bundle.** This packs and checks the bundle on the Mac (about 35 minutes and 3.8 GB in `~/rag-bundles`), uploads it and marks it as the one to serve (it is served once the images are published). `deploy/aws/site.sh bundle VERSION` publishes a bundle already packed in `~/rag-bundles` without packing again.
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

If Docker's push fails with `EOF` or an upload with `socket is closed`, the Mac's network is dropping IPv6 connections to AWS (seen on 2026-12-15). Turn IPv6 off for Wi-Fi while pushing (`networksetup -setv6off Wi-Fi`, then `networksetup -setv6automatic Wi-Fi`) and run the step again; images already in the registry are skipped.

`deploy/aws/site.sh status` shows the published image and bundle, whether each key is stored (never its value), and whether the server is running.

## What stays up without the API

The web server (the proxy container) starts on its own and is stopped by nothing but a deploy, which replaces it in seconds. The API is the slow part: it loads the index for minutes at every start, and is stopped for the whole nightly run.

| While the API is | Home, Energy pages, Forecast Explorer, Latest changes | Research Assistant, Shared Research, investigations, MCP server |
| --- | --- | --- |
| stopped for the nightly run | up | paused, with about when they are back |
| stopped for a deploy, a new bundle or a rollback | up, apart from the seconds in which a deploy replaces the web server | an error |
| started but still loading its index, after either | up | shared answers work; a question, an investigation or an MCP search waits until the index is loaded |
| unable to start | up | an error; after a nightly run, the pause first, until the start gives up (20 minutes at most) |

What this does not cover: the pages are down whenever the server, Docker, the web server or the data disk is. A deploy whose new web server does not start takes them down until the previous images are back. One that starts but serves nothing is not noticed by the deploy, only by the `SiteDown` alarm; run `deploy/aws/site.sh rollback` then. The Sources page opens, but its lists come from the API.

## Automatic deploys from GitHub

After each merge to `main`, once the offline tests have passed, the `Deploy` workflow (`.github/workflows/deploy.yml`) runs `deploy/aws/site.sh deploy` on a GitHub ARM machine (free for a public repository): it builds both images, pushes them, uploads the server's start-up files, and asks the server through Session Manager's run command to restart onto them. A merge that changes nothing the site runs (only evals, docs or tests, the page's own tests in `web/` included; the lists are `SITE_FILES` and `PAGE_TESTS` in `site.sh`) is not deployed. Release tags are not deployed.

The server has room for only one copy of the API, so a deploy replaces the running containers one after the other. **The pages are away for seconds**, while the web server is replaced. **What needs the API is away or slow until the new API has loaded its index**, which takes minutes ([what stays up](#what-stays-up-without-the-api)). If the new API never passes its health check (the start script waits up to 20 minutes), the server is restarted onto the images and start-up files that were running and the workflow fails, so a failed deploy shows as a red run on GitHub. If GitHub's run is cut off before it can do that, the server keeps retrying the new images every two minutes; run `rollback` then, which goes back to the last images that worked. Until a restart sees the new images work, `deploy/aws/site.sh status` shows `new-untried` after the previous images, and the next deploy counts the last ones that worked, not the untried ones, as those to go back to. Running the same deploy again tries its images again. A commit older than the one being served is never deployed (tests for two merges can finish out of order).

To roll back, open the `Deploy` workflow on GitHub, choose **Run workflow** and pick `rollback`: the server goes back to the images that ran before the last deploy. Running rollback again undoes it. From the Mac, `deploy/aws/site.sh rollback` does the same, and `deploy/aws/site.sh deploy` deploys the checked-out commit.

**Rolling back past an archive upgrade.** Version 9 is the newest; [take it back](#taking-the-archive-back-from-version-9-on-the-server) first, before a release that only knows version 8 or 7. A rollback changes the images, not the archive. A release that only knows schema version 7 keeps the site up on an archive at version 8, but its nightly run refuses that archive. So before going back to such a release, take the archive back to version 7 with the newer release's code ([command](ingestion.md#take-back-the-yearly-forecasts-table)), with a backup made and no nightly run under way. That release also does not know EIA's price index series (`CICPIUS`): if it is [switched off](forecast-files.md#permissions-and-the-off-switch), EIA's report text, withheld because of it, is published again after the rollback.

Once a new publisher's documents are in the index, a release from before that publisher was allowed in the public index refuses to start on it, so going back that far means first rolling the index back to a bundle without them ([below](#switching-the-live-index)).

Your steps, once:

1. Update the stack with the new template (CloudFormation console, the stack, **Update**, replace the template with `deploy/aws/template.yaml`, keep every parameter). It adds the GitHub sign-in, the deploy role and the restart command, which are free, and changes nothing on the server. From then on `deploy/aws/site.sh restart` uses that restart command too.
2. Copy the stack's `DeployRole` output. On GitHub, open the repository's **Settings, Secrets and variables, Actions, Variables** and add a repository variable `AWS_DEPLOY_ROLE` with that value. It is a name, not a key: it is useless without a run on `main` of this repository.

## Switching the live index

The index the site searches is a *bundle*: the public passages, keyword index and vectors, packed on the Mac with a manifest of every file's checksum. Changing the index never rebuilds the app. To put a new one live, run on the Mac:

```bash
deploy/aws/site.sh bundle
```

It packs the current public index into a new version named after the time (about 35 minutes), uploads it, marks it as the one to serve, and restarts the site onto it. The server downloads it, checks every file against the manifest, and switches only if all of them match. Only the API restarts; the web server keeps running and serves the new bundle's pages as soon as the switch is made. The API is away while the server unpacks and checks the new bundle and loads it, about 10 minutes: it is stopped before the unpacking, because beside a running API the 2 GB server runs out of memory. If the API does not come up healthy on the new bundle, the command puts back the bundle that was serving and fails. The manifest is uploaded last and the switch is made only after both uploads succeed, so a broken or half-finished upload is never served.

To go back to the bundle that was serving before:

```bash
deploy/aws/site.sh rollback-bundle
```

The server keeps two bundles installed (about 3.8 GB each on the data disk): the one it serves and the one this would go back to, `previous-bundle-version` in `deploy/aws/site.sh status`. So going back needs no download. Running it again undoes it. After a failed `bundle` it still goes back to the bundle before the one now serving, and the server removes the failed one, which can be served again with `deploy/aws/site.sh bundle VERSION`. If a `bundle` command is cut off, it goes back to the bundle that was serving when the command began.

Only bundles packed on the Mac are in the bucket. One the nightly run built exists on the server alone, so once the server has removed it, it cannot be brought back. If the site does not come up on the bundle to go back to, the command returns to the one that was serving and fails.

## Taking a data series off the site

```bash
deploy/aws/site.sh series off RNGWHHD
```

This takes a series off every published file at once, with no deploy, index change or restart, and works during the nightly run. `deploy/aws/site.sh series status` lists the series and their IDs, and `series on ID` puts one back. Wait for it to say that every publication was replaced. If switching a series off fails part-way (on a full disk, say), it takes all forecast files and briefings down, so the Explorer says the forecasts are unavailable and no briefing is shown until you run it again; only a command killed outright can leave old files shown, and the next publish (or running it again) fixes that. While any of EIA's series is off, the Research Assistant and the MCP search leave out EIA's reports and articles, the saved answers that read them are hidden, and investigations are paused; EIA's items also leave the news list and the new documents, since a title can state a figure. Switching it on again restores them. What the switch covers, its limits, and what a page already open keeps showing, are in [forecast-files.md](forecast-files.md#permissions-and-the-off-switch).

The decision is the file `/data/index/series-off.json` on the data disk. It is not in the daily backup, so after moving to a new data disk switch the series off again before the site opens. Rolling back to images built before this command existed would publish without it; images built before it covered the Assistant would answer from EIA's reports again, and images built before the news list would show EIA's titles in the new documents again.

## Taking a publisher off the site

For a publisher whose documents are searched, such as Ofgem. Follow the steps in order: merging the change first does not work. The API refuses to start on an index that still holds the publisher, so the deploy goes back to the release before and the publisher's titles come back. The code's part is rehearsed offline (`tests/test_publisher_removed.py`); the steps have not been run on the server. This is not the way to take EIA's outlook (`eia_steo`) off: every forecast page rests on it.

**What visitors notice.** The publisher stays on the site until step 5. From step 4 to the end of step 6, the pages made from forecast files (Explorer, topic pages, news list, Latest changes) say their data is not available, because a bundle packed on the Mac holds none of those files. Search answers from the Mac's index, which is older than the server's, until step 6. The Assistant is away for about 10 minutes in step 4, some minutes in step 5 and the whole run in step 6.

1. **Prepare the change on a branch, and do not merge it.** In `sources.json`, set the publisher's `"public_index"` to `false`. If the nightly run collects it, add it to `PAUSED_SOURCES` in `scripts/daily/run.py`: the server refuses to collect a publisher that is not public, and every night would end as partial with an email. Add it to `TAKEN_OFF` in `tests/test_withheld_answers.py`, and never to `NEVER_PUBLIC` in `api/answer.py`, which would show old answers that rest on it. Get the tests to pass.
2. **Switch the nightly run off.** This does not stop a run that is going: step 4 then says so and changes nothing, and `deploy/aws/site.sh bundle VERSION` serves the packed index once the run has ended. A run between steps 4 and 5 still uses the old `sources.json` and puts the publisher back in the index.
   ```bash
   deploy/aws/site.sh daily-off
   ```
   The nightly run cannot leave the publisher out by itself: its check refuses an index that lacks passages of the one being served.
3. **Build the public index without the publisher**, on the Mac, in the main checkout (the one with `data/`), with the branch from step 1 checked out and nothing else using `data/chroma`. The first command deletes the Mac's public collection, which is made again from the full one by the second, with no paid call. Without it the packing in step 4 is refused, because deleted passages stay in the collection's files.
   ```bash
   uv run python -c "from scripts.indexing.public import drop_collection; from scripts.retrieval.index import PUBLIC; drop_collection(PUBLIC.chroma, PUBLIC.collection)"
   uv run python -m scripts.indexing --build-public
   ```
4. **Serve that index**, from the same checkout and branch (about 35 minutes to pack, then about 10 to load). If the site does not come up on it, the command goes back to the old index; stop there.
   ```bash
   deploy/aws/site.sh bundle
   ```
5. **Merge the branch** and wait for the `Deploy` workflow to succeed. This takes the publisher's titles, dated events, briefing items and saved answers off the site. If the deploy fails, the old release is back and so are they: find out why before going on, and leave the nightly run off.
6. **Rebuild the pages' files with one run by hand.** First leave the note that a restored archive leaves (in a session on the server: `aws ssm start-session --target SERVER_ID`):
   ```bash
   echo by-hand | sudo tee /data/index/archive-restored
   ```
   With it the run builds the server's public collection afresh, which still holds the publisher's passages in its files, and compares texts instead of document numbers, which can differ between the Mac and the server. Without it the run cannot switch, and nor can any later night. Then, on the Mac:
   ```bash
   deploy/aws/site.sh daily-run 1.00 allow-growth
   ```
   `allow-growth` is there because everything newer than the Mac's index counts as growth; what the server has embedded before is not paid for again. The run spends what a night does, at most the $1.00 named. If the run fails, the index from step 4 keeps serving and the forecast pages stay empty: read its email and run it again.
7. **Check, then switch the nightly run on again.** The Explorer and the news list are back, the Sources page does not list the publisher, and a search for one of its titles finds nothing of it.
   ```bash
   deploy/aws/site.sh daily-on
   ```

**Going back can undo this:**

- **`rollback-bundle` between steps 4 and 6** serves the index that still holds the publisher. Once step 5 is done, the API does not start on it: the command says so, goes back to the index from step 4 by itself and ends with an error. The API is down until then. After step 6 the previous index is the Mac's, without the publisher.
- **Rolling back the images** (`rollback`, or the workflow's) to a release from before step 5 brings back the old `sources.json`: saved answers that used the publisher are shown again, so are its titles wherever a kept bundle still lists them, and the next nightly run collects it and puts it back in the index. If you must, switch the nightly run off first, and return to the newer release as soon as you can.

If the publisher also has [headlines](#headlines-from-other-outlets) on the topic pages, take them down with `deploy/aws/site.sh headlines off ID`: they follow their own switch.

## Taking down a visitor's answer

```bash
deploy/aws/site.sh answer remove https://SITE/answers/ID
```

The Privacy page tells visitors to ask for this in the project's GitHub issues, which anyone can read. If a request repeats the personal detail, delete the issue as well: closing or editing it leaves the text readable.

Give it the address of the answer's page, or just the ID at its end. The answer leaves the public list and its link stops working at once: the page then says that the answer was taken down, and its quoted passages and feedback are closed too. Nothing is deployed or restarted, and it works during the nightly run. Wait for `Took down ID`. If a visitor marked the answer as wrong and got a second one to the same question, the command names that one as well; run it again with that ID to take it down too. `answer add` with the same address puts an answer back.

The question and answer are not deleted at once. They stay in the server's private run store until 90 days after the question was asked (the next daily clean-up, if it is older already), and in the daily backups for 7 days more. The decision is kept in the run store, so a restore from a backup made before it brings the answer back: run the command again after one. Rolling back to images built before this command existed opens the link again, though the answer stays off the list. A page already open in someone's browser keeps showing the answer until it is reloaded.

## Headlines from other outlets

The topic pages can end with headlines from Carbon Brief, EIA and GOV.UK ([what is shown](forecast-files.md#headlines-from-other-outlets)). Each outlet is off until you switch it on:

```bash
deploy/aws/site.sh headlines on carbon desnz
```

The next nightly run reads their feeds and the strip appears. `headlines status` lists the outlets with their IDs, and `headlines off carbon` takes one down at once, with no deploy or restart; switched on again, headlines read in the last three days are back at once. EIA (`eia_news`) refuses the project's reader at present, so switching it on would only bring a notice by email each night. Carbon Brief's licence is for non-commercial use. The decision is the file `/data/index/headlines-on.json`, which is not in the daily backup: on a new data disk every outlet is off.

## The daily briefing

Each nightly run lists what is new, and writes a briefing from it only once you turn the trial nights on:

```bash
deploy/aws/site.sh briefing-trials-on
```

From the next night the paid models pick, research, write and check a briefing, and you read it on the dashboard, where you mark it good or not. Nothing of it is public: no page, file, search or answer mentions it, and visitors are not told that one was made.

- **Spend.** A night can spend at most $0.10, apart from ingestion's $0.20 and also when it is run again. While publishing is off the trial has a cap of its own too: it ends by itself after ten nights with a draft, or before a night that could take it past $1.00 in all. Quiet nights cost nothing and do not count; a night that fails counts for the money only, and emails you. The email of its last night says that the trial is over.
- **Again.** Running `briefing-trials-on` again starts a new trial of ten nights and $1.00 from that day, after a change you want to see at work, say.
- **Time and memory.** The night's briefing runs near the end of the nightly run, in a process of its own that gives its memory back before the index is switched. If the server runs out of memory that process is stopped first, and after 30 minutes it is stopped as well. The night then counts as failed and the new index is served as usual.
- **Off.** `deploy/aws/site.sh briefing-trials-off` calls no paid briefing model from the next night on, also once briefings are published. What was made stays. The decision is the parameter `daily-briefing-trials` (the day you turned it on, or `off`; never set reads as off), so it needs no deploy or restart.

Until you turn publishing on, every briefing stays such a private trial:

```bash
deploy/aws/site.sh briefings on
```

It is refused, saying what is missing, until three things are there:

- **The final test.** The held-out test days were scored in one complete pass, and the briefing told at least 80% of the required stories the archive held (the pass mark, set on 24 December 2026, before any paid pass). A story counts as missed if the provider lost it or the judge's answer about it could not be read; the same pass with `--from RESULT` keeps every night and answer it has, asks the judge again only for the answers that could not be read and makes again only the nights in which the provider lost a required story or whose failed reranking stopped the test. A test completed that way counts, and `briefings on` says so. Any other second pass over those days is a repeat, which is refused and never counts, wherever the results were saved; only one whose files were deleted, or that ran in another clone or on another machine, goes unnoticed. The test must have been scored by the scoring rules, judge's instructions and judge model (`gpt-6-luna`) approved that day. After it, `uv run python -m evals.briefing.publishing_record RESULT` writes `scripts/deploy/briefing_test.json` from the result folder; commit it and merge it, and the next deploy brings it to the server. It holds totals only, nothing of the test days.
- **Source coverage.** In that test the nightly sources held at least half of the stories a briefing should have had, and none of the sources it counted has been paused since.
- **Ten trial nights.** Ten nights each drafted a briefing that was kept private. Quiet and failed nights do not count, and two runs of one day are one night.

The rest is yours to decide: whether an error the test's judge reports still stands once you have read it beside its source, and whether the trials are good enough. From the next night, a night that drafts a briefing publishes it, with no end of its own as long as `briefing-trials-on` stands; trials made before stay private. `briefings off` stops new briefings and leaves the published ones as they are (taking one down is a separate withdrawal), and `briefings status` says which it is; the dashboard shows it too. Neither needs a deploy or restart. The decision is the file `/data/index/briefing-publishing.json`, which is not in the daily backup: on a new data disk publishing is off.

A published briefing can be corrected, withdrawn or brought back to an earlier version, each published at once with no deploy, restart or nightly run:

```bash
deploy/aws/site.sh briefings show 2026-12-14 > corrected.json      # edit the items' sentences in corrected.json
deploy/aws/site.sh briefings correct 2026-12-14 --file corrected.json --note "The rise was 3%, not 4%."
deploy/aws/site.sh briefings withdraw 2026-12-14 --reason "It rested on a misread table."
deploy/aws/site.sh briefings restore 2026-12-14 --version 1
```

`show` prints the briefing as the store keeps it (`--version N` an earlier one; the server's run output wraps it, so keep only the JSON). `correct` sends the file through the bucket into `archive/briefings/corrections/` on the server, where it stays as the record of what was sent, and makes it the next version: the page shows the note with its day and links to every earlier version (`/briefings/DAY/vN`). `withdraw` keeps the address and shows only the reason, and the list marks the day withdrawn; `restore` makes the chosen version current again, as a new version. Each writes the public copy again every time it runs, also when the store already holds the change: if one ends with "Not finished … Run this again", the change is saved but the site may still show the old text, and running the same command again publishes it ("Nothing to change in the store … The public copy was written again"). Every version is kept in `index/briefings/history/`, which the daily backup includes. A publisher's own revision of a document is not a correction: the next night lists the revised document and may write a new item about it, in that night's briefing.

## Alerts when the site is down

The server reports one healthy minute to CloudWatch for each minute in which the site works, seen through the web server: the home page and one data file are served, the API answers its health check, and the data disk has the room to save a question (100 MB; on a full disk every question fails, though the health check answers). During the nightly run, which stops the API, only the page and the file count. The check looks at whether the files are served, not at how the page looks in a browser. When none has arrived for 10 minutes, the `SiteDown` alarm emails you, and it emails again when the site is back. Ten minutes rather than five, so that a usual deploy or restart, which takes the API away while the index loads, does not email you. In practice the email comes about 16 minutes after the last healthy minute (measured on 2026-12-15): while that minute is still recent, CloudWatch looks back past the 10 periods and counts it. A restart that also downloads a new index bundle can take longer and send a down email followed by an "OK" one. A dead server sends nothing, so it raises the same alarm. The start script installs the heartbeat on the server, so a deploy brings it there.

Your steps, once:

1. Update the stack (CloudFormation console, the stack, **Update**, replace the template with `deploy/aws/template.yaml`) and set the parameter `AlertEmail` to your address (left empty, the alarms still go off in the CloudWatch console but email nobody); keep every other parameter. It adds the two alarms and the email topic, which are free.
2. AWS emails you "AWS Notification - Subscription Confirmation". Click its link once, or no alert reaches you.
3. Deploy once (merge to `main`, or `deploy/aws/site.sh deploy`), so the server gets the heartbeat. Until then `SiteDown` is in alarm, because nothing reports. It clears within a minute or two of the first healthy report.

To try it: stop the API on the server (`aws ssm start-session --target SERVER_ID`, then `sudo docker stop $(sudo docker ps -qf name=api)`), wait for the email (about 16 minutes), and then `sudo systemctl restart rag-assistant` and wait for the "OK" email. The alarm's history is in the CloudWatch console under **Alarms**.

**When the site is down:** the alarm goes off when the pages or only the API are down, or the data disk is full. Its email names only the health check, because that text is part of the stack. So open the site first: if the pages load, the web server is fine. If they load but say that data is missing, the pages' data files are gone: a `series off` that failed part-way removes them all on purpose, and `deploy/aws/site.sh restart` or running that command again publishes them. For a full disk, see [below](#when-a-disk-is-getting-full). `deploy/aws/site.sh status` shows whether the server is running and what it is meant to serve. On the server, `sudo journalctl -u rag-assistant -n 50` shows the start script's last output, and `sudo docker compose ls` and `sudo docker ps` show the containers. `deploy/aws/site.sh restart` restarts the site; `rollback` serves the images that ran before the last deploy. If `ServerFailing` went off, stop and start the server in the EC2 console, which moves it to healthy hardware (the data disk is kept).

## Daily backup

Visitors' saved runs and feedback, and the question log, exist only on the data disk, so once a day the server copies them into the bucket. It uses SQLite's own backup, which copies a consistent state while the site keeps running, zips the copies and uploads them (it fails, and so reports nothing, until the site has made its run store) as `backups/2026-12-15/runs.tar.gz`. Published briefings, kept beside the bundles in `index/briefings/` and in no bundle, go beside them as `briefings.tar.gz` once there are any, and the private briefing store beside the archive (`archive/briefings/`) as `briefing-trials.tar.gz`. A restore puts each back in its own place, moving the folder it replaces aside; the private store goes back only beside the archive, where nothing is served, and a briefing archive holding a link, a device, an absolute path or a path leading up is refused before anything changes. If the backup holds briefings that cannot be downloaded, the restore says which, changes nothing and ends with a failure; run it again. It also runs ten minutes after the server boots and after the timer is first installed, so the first one does not wait for 03:00. The bucket deletes backups after 7 days. A backup that fails, or does not run, sends no report, and after 26 hours the `BackupMissing` alarm emails you.

The stack update in "Alerts when the site is down" also adds this backup's permission, its 7-day rule and its alarm. A deploy then brings the backup timer to the server, and the first backup follows ten minutes later.

**To restore** (onto a new data disk, or to undo damage), pick a day from the bucket's `backups/` folder in the S3 console and run on the server:

```bash
sudo bash /opt/rag/server/restore.sh 2026-12-15
```

It stops the API, moves the files it replaces to `/data/runs/replaced-TIME/` (nothing is deleted), puts the backup's files in place, and restarts the site. Runs saved after that backup are lost, unless you take them back from the `replaced-` folder.

A restore also brings back published briefings as they were that day: a correction, withdrawal or restore made after the backup is undone, and the old text is public again. Repeat each such change at once after the restore, with the same `deploy/aws/site.sh briefings ...` command (keep the corrected file on the Mac for this). The steps leave no moment to do it before the site serves the old text: the restart publishes the briefings from the restored store in its first minute, and the web server serves them while the API is still loading, so the old text stays public until the repeated command has finished, which is after `restore.sh` returns (often several minutes, at most about 20) and about a minute more.

## Daily ingestion

Each night at 03:30 UTC the server collects the daily sources into its own copy of the archive, rebuilds the indexes and serves the new public index if every check passes (`python -m scripts.daily`, run by `deploy/aws/server/daily.sh`). The server collects STEO and Ofgem workbooks and native PDF text. The Mac adds missing PDF tables from the archived files (docs/ingestion.md).

- **Only part of the site works during the run.** Home, the Energy pages, the Forecast Explorer and Latest changes keep working, because the web server hands out their files itself. The Research Assistant, investigations, Shared Research and the MCP server say that they are paused and about when they are back: 95 minutes after the start (nights have taken 82 to 92). They come back once the API has loaded its index; the pages stay up meanwhile. The server has 2 GB of memory and the API uses most of it, so the API is stopped for the run, with 4 GB of extra swap on the data disk, and started again afterwards (Karim, 2026-12-15: try 2 GB first, upgrade to t4g.medium if a run fails).
- **Forecast Explorer.** After the public index passes its checks, the forecasts step rebuilds the STEO values from archived workbooks. It writes checked JSON into the staged bundle and checks its digest again before activation. The manifest stays compatible with older API images. The run then copies the served bundle's files to `/data/public`, where the web server reads them and the API checks investigations against them, and every start of the site does so too, which finishes a copy that was cut off. Pages already open keep the version they opened for at least 48 hours ([how](forecast-files.md#on-the-site)). Restart the site after a manual rollback. Code from before a series was tracked refuses the Explorer files that list it, so after going back to such code roll the bundle back too. An older bundle without forecasts hides the Explorer's tab and the Energy menu. A missing workbook archive blocks replacement of an existing forecast bundle.
- **Status of each section.** Whatever its result, a run ends by writing `/data/public/status.json`, from which the pages say whether each section was updated, had nothing new, was partly updated or failed. A killed run writes nothing, and the pages call a section late 36 hours after its last check ([how](forecast-files.md#when-each-section-changed)).
- **Passage cache.** Keep `forecast-passages.json` beside the private archive. A compatible cache from the same archive avoids repeating the initial search. Without one, the first pass over 23 editions and six series could cost about $0.35. WTI's searches are on hold and not among them ([how to estimate and release them](forecast-files.md#report-passages)). At the default cap this may take multiple nights. Each completed search is saved. When the cap stops the searches, the run ends as partial: the new index is served with the previous bundle's Explorer files, and the next night carries on from the saved searches. The server reads the existing Cohere parameter for reranking.
- **Latest observations.** The run reads daily prices and weekly storage from EIA's data API, which is free but needs a key. Daily WTI is not requested yet ([why](ingestion.md#collect-latest-observations)). Register at https://www.eia.gov/opendata/register.php (EIA emails the key), add it to the main checkout's `.env` as `EIA_API_KEY=...`, then run `deploy/aws/site.sh secrets`. The next run reads it; the site needs no restart. Without a stored key the run still updates everything else, ends as partial and emails that `EIA_API_KEY` is not set.
- **Spend.** Query and document embeddings, reranking and summaries stop at `INGESTION_DAILY_CAP_USD`, $0.20 a day for the nightly run. Prepared explanations have a cap of their own, $0.25 for each STEO edition ([forecast files](forecast-files.md)), and are off until `deploy/aws/site.sh explanations-on` (`explanations-off` stops them; nothing else in the run changes). The daily briefing has its own cap as well, $0.10 a night and $1.00 a trial, and is off until `briefing-trials-on` ([the daily briefing](#the-daily-briefing)). The night a new edition arrives, the run takes a few minutes longer while they are written.
- **Growth limits.** Before anything is embedded, the run counts the passages that are new or changed since the served index. Above 5,000 it carries on and emails you; above 25,000, or 15,000 in one file, it stops as failed, names the largest files and spends nothing on embedding. An ordinary quarter's Ofgem files are about 12,000 passages and an outlook edition about 4,000. If the files do belong in the index, run once by hand with `deploy/aws/site.sh daily-run 1.00 allow-growth`; the spend cap still applies.
- **A run that does not succeed emails you** through the same alert topic as the site-down alarm, with the step and the reason. A run killed before it could say why (137 is out of memory) still emails its exit status, one that stops before it touches the site (a parameter that cannot be read, no room on the disk) emails what it was doing, and the dashboard shows the step it was killed in with the time and memory of the steps before it ([usage](usage.md#what-each-step-took)). A failed run leaves the previous index serving; a partial run (a source, the Explorer files or an explanation failed, the corpus grew a lot, or vector search lost one or two sampled passages) serves the new index and still emails.
- **A night that never ran emails you in the morning.** Each night leaves the time it ended in `/data/daily-run-ended`, unless it could not send its email. At 08:30 UTC the server checks that time (`deploy/aws/server/daily-watch.sh`) and emails if no night has ended since 03:30: the run never started, was killed together with its script, or could not send its own email. It also notices a replaced server, which does not keep the nightly switch. While the nightly run is switched off (`daily-off`, for a supervised night say) the check stays quiet, and counts again from the first morning after `daily-on`. The first morning after this is installed only starts the count.
- **Stopping a run.** `sudo systemctl stop daily-run` on the server, or the run's own limit of 4 hours, ends its container first (within about 20 seconds), then emails you and starts the site again.
- **No down email for the nightly stop.** While the run is going, and until the API is back, the heartbeat checks that the home page and one data file are served. The `SiteDown` alarm stays quiet if they are, and goes off if the web server dies in the night. A run that fails sends its own email. If the API does not come back after the run, the pause ends, the parts that need it show an error, and the alarm goes off.
- **Deploys wait for the run.** A deploy, `bundle`, `restart` or rollback during the run is refused and changes nothing (the server answers with status 75); run it again once the run has ended and the site is back. A run that would start while a deploy is starting the site is skipped and emails you.
- **EIA's two weekly reports are left out of the nightly run**, each a source of its own. The gas storage report (`eia_gas_storage`) waits for its first collection to be approved; its page shows one week at a time, so a week that passes meanwhile is lost. The petroleum report (`eia_petroleum`) must stay out until its collector is repaired, since it cannot read EIA's real page ([why](ingestion.md#the-petroleum-report-why-it-is-paused)). To switch one on, take its name out of `PAUSED_SOURCES` in `scripts/daily/run.py`. The Sources page lists each once it is collected.
- **BLS is left out of the nightly run** (paused by Karim, 2026-12-15) until its first real collection is approved. Its collector reads the monthly price indexes again, from BLS's data API, but no release text ([why](ingestion.md#collect-us-consumer-prices)). `PAUSED_SOURCES` in `scripts/daily/run.py` lists it. The archive keeps the CPI releases it has.
- **The Treasury's forecasts, the Fed's projections and BEA's PCE prices are left out of the nightly run** until their first collection is approved and checked ([how to switch them on](ingestion.md#the-economy-pages-sources-at-night)). BEA needs a key: register at https://apps.bea.gov/api/signup/ (BEA emails an activation link), add it to the main checkout's `.env` as `BEA_API_KEY=...`, then run `deploy/aws/site.sh secrets`; `status` lists `bea-api-key`. The run passes it on when stored; without it, once BEA is switched on, that source alone fails and the run ends as partial.
- **The UK energy department's announcements are left out too**, until their first collection is approved ([what it would take](ingestion.md#collect-uk-energy-department-announcements)). The Sources page lists the department once they are collected, or once its [headlines](#headlines-from-other-outlets) are shown. Until then a search of it, by the Research Assistant or over MCP, says that the index holds nothing from it and names the publishers that can be searched.
- **The archive is copied off the server every night.** From the first run on, the server's archive is the only full one. Each run first copies it to `/data/archive/backups/` (the last 7 kept), and that copy then goes to the bucket as `backups/DAY/eia.sqlite3`, kept 7 days like the other backups (about 3 GB in all, roughly $0.07 a month; Karim, 2026-12-15). A failed upload emails you. [How to bring one back](#restoring-the-archive).
- **Disk.** Between runs about 29 GB of the 40 GB data disk are in use (2026-12-24): two installed index bundles of about 5 GB each, the vector store about 6 GB, the corpus and keyword index about 2.4 GB, 7 archive copies about 3 GB, 4 GB of swap files, and the archive with copies made before upgrades. A run needs the most when it switches the index: it builds the new bundle (about 5 GB) while it holds a second copy of the vector store's database (about 3.4 GB), which is about 37 GB in all. That is worked out from the code and the files' sizes. From the next run on, each run's record holds the least room the disk had left at every step ([usage](usage.md#what-each-step-took)). Before a run touches the site it works out what it needs from the sizes of the served bundle and that database, with 500 MB for the night's own additions (`deploy/aws/server/run-needs.sh`). With less room than that it does not start, and emails you ([what to do](#when-a-disk-is-getting-full)).
- **Swap.** During the run two files on the data disk, `/data/swapfile` and `/data/swapfile-extra`, 2 GB each, add to the 2 GB on the system disk. The second came after a night that got down to 0.63 GB of free memory and swap (2026-12-24). The run makes a file that is missing, switches both on before it stops the API, and both off when it ends; the files stay. A run that finds no room for them does not start, and emails you.
- **The served bundle.** After a run switches the index, the server records the new bundle as `bundle-version` (and the old one as `previous-bundle-version`), so `deploy/aws/site.sh rollback-bundle` and the next start keep working as before. If the run is killed before it can do that, the next start does it (`deploy/aws/server/record-bundle.sh`).

**Your steps, once the public index is live:**

1. **Update the stack** so the server may email the alert topic, record its bundle and read the uploaded vector store, and grow the data disk from 20 to 40 GB (about $1.60 a month more). The first deploy's command, with the new size:
   ```bash
   aws cloudformation deploy --profile rag-deploy --region eu-north-1 --stack-name rag-assistant --template-file deploy/aws/template.yaml --capabilities CAPABILITY_IAM --parameter-overrides DataVolumeSize=40
   ```
   The disk grows while the site runs. A few minutes later, make the file system use the space (it prints the new size, about 40G):
   ```bash
   deploy/aws/site.sh grow-disk
   ```
2. **Copy the vector store** (about 6 GB; the bucket deletes its copy after a day, so it costs a few cents at most):
   ```bash
   deploy/aws/site.sh chroma
   ```
3. **Check the failure email** (spends nothing; the parts that need the API pause for a few minutes while it restarts). Expect an email titled "Daily ingestion stopped without a report":
   ```bash
   deploy/aws/site.sh daily-test-failure
   ```
4. **Run once by hand** with a higher cap for the first backfill of the new sources, and check the result (existing passages unchanged, checks passed, index switched):
   ```bash
   deploy/aws/site.sh daily-run 1.00
   ```
   The run backs up the archive first (`data/archive/backups/` on the server, the last 7 kept) and serves nothing unless every existing passage is still there under the same ID with the same text; its record says which checks passed. The cap counts every run on the same UTC day, so switch the schedule on from the next day.
5. **Switch on the nightly run** (`deploy/aws/site.sh daily-off` switches it off):
   ```bash
   deploy/aws/site.sh daily-on
   ```
   A replaced server does not keep this switch: run `daily-on` again on it (the morning check emails you until you do).

### Restoring the archive

To undo damage to the archive, pick a day from the bucket's `backups/` folder and run on the server, not during the nightly run:

```bash
sudo bash /opt/rag/server/restore-archive.sh 2026-12-15
```

A day's copy was taken before that night's run changed anything. The script checks the copy, stops the API, moves the present archive to `/data/archive/replaced-TIME/` (nothing is deleted; remove the folder once you are satisfied, as it takes about as much disk as the archive), puts the copy in place and restarts the site. It refuses, and changes nothing, while the run is going or while the Mac has the archive checked out.

**The search index is newer than a restored archive, and is brought in line by the next run.** You need not roll it back, and `rollback-bundle` alone would not do it, since only one earlier bundle is kept. The run collects again what the copy lacks, and those documents get other numbers in the archive. The script therefore leaves a note, `/data/index/archive-restored`, and the run then compares texts instead of numbers, once, until an index built from the restored archive is served. It also builds the public vector collection anew from the full one, because the switch refuses a collection that has had passages deleted; that costs nothing but makes the run longer. Do not restore by copying the file by hand: without the note every later run fails its `existing_passages` check. (If that has happened, `echo by-hand | sudo tee /data/index/archive-restored` lets the next run through.)

- **Until that run**, searches and answers work as before, but opening the text around a passage collected after the copy gives an error. It never shows another document's text. `deploy/aws/site.sh daily-run` closes the gap at once.
- **If a source cannot be read that night** and passages of the served index are still missing, the run fails with an email and the present index keeps serving, until a night on which every source can be read.
- **Texts a publisher has replaced since** cannot be collected again. The run leaves them out and emails how many.

### If the data disk is lost

The bucket holds the archive's nightly copies and visitors' runs for 7 days, but not the nightly indexes, the vector store, the downloaded workbooks or the site's switches. With a new, empty disk mounted at `/data`:

1. The start script fetches the newest nightly copy of the archive by itself. The site does not start yet, because the index it was serving was built on the lost disk.
2. On the Mac, publish the newest bundle in `~/rag-bundles` with `deploy/aws/site.sh bundle VERSION`, or pack a new one with `deploy/aws/site.sh bundle`. The site comes up on that older index.
3. Bring back visitors' runs with `restore.sh` ([above](#daily-backup)), and switch off again any series that was off and on any headlines that were on.
4. Copy the vector store from the Mac with `deploy/aws/site.sh chroma`, and the workbooks under the Mac's `data/` to `/data/archive/`. Without the workbooks a run keeps the Explorer files of the bundle being served.
5. Run `deploy/aws/site.sh daily-run 1.00 allow-growth`: everything newer than the Mac's vector store is embedded again, which costs money and can pass the nightly limits. If the server was replaced too, switch the nightly run on again with `deploy/aws/site.sh daily-on`.

These steps for a lost disk have not been rehearsed on the server.

### Taking the archive back from version 9 on the server

Version 9 adds the `forecaster_figures` table ([ingestion](ingestion.md#take-back-the-forecaster-figures-table)). Before going back to images from before it, follow the steps for version 8 below with two changes: name the copy `eia-at-version-9.sqlite3`, and use `revert_forecaster_figures` in the command. It refuses an archive at any version but 9 and changes nothing then. To go back further, run the version 8 command after it. This has been tested on small archives only, not on the server or on a copy of the live archive.

### Taking the archive back from version 8 on the server

Version 8 adds the `yearly_forecasts` table ([ingestion](ingestion.md#take-back-the-yearly-forecasts-table)). Code from before it refuses a version 8 archive, so the nightly run would fail every night (the site stays up). Before going back to images from before version 8 (`deploy/aws/site.sh rollback`, or the `Deploy` workflow's rollback), take the archive back first, with the newer images still in place. Not during a run.

1. From the Mac, switch the nightly run off:
   ```bash
   deploy/aws/site.sh daily-off
   ```
2. On the server (`aws ssm start-session --target SERVER_ID`), stop the API, keep a copy of the archive, and take it back. It prints the number of collected forecasts it drops; the Treasury's file can be collected again for free.
   ```bash
   sudo docker stop rag-assistant-api-1
   sudo cp -p /data/archive/eia.sqlite3 /data/archive/eia-at-version-8.sqlite3
   sudo docker run --rm --user 1000 -v /data/archive:/srv/rag/archive "$(sudo docker inspect -f '{{.Config.Image}}' rag-assistant-api-1)" python -c "import sqlite3; from scripts.ingestion.storage import revert_yearly_forecasts as r; r(sqlite3.connect('/srv/rag/archive/eia.sqlite3'))"
   ```
   The same `docker run` wrapper made the backup on the server on 23 December 2026; the taking back itself was rehearsed on a copy of the live archive on a Mac, not on the server. It refuses an archive at any version but 8 and changes nothing then. It runs in one transaction, so a failure leaves the archive at version 8.
3. From the Mac, start the site again, then roll the images back if that was the aim:
   ```bash
   deploy/aws/site.sh restart
   deploy/aws/site.sh rollback
   ```
4. Switch the nightly run on again with `deploy/aws/site.sh daily-on` once the served images and the archive's version agree.

To undo it, put the copy from step 2 back with the API stopped (`sudo mv /data/archive/eia-at-version-8.sqlite3 /data/archive/eia.sqlite3`), then `deploy/aws/site.sh restart`. Going further back, to version 6, works the same way with `revert_observation_versions`, after this step.

## News-attention trial

Switched off on 2026-12-21 after one night, all refused; the meter uses GDELT's daily files instead ([why](news-attention.md)). The commands below stay for the record.

For seven nights the server can ask GDELT, a free project that counts the world's news, how many articles mentioned oil. It decides whether GDELT is reliable enough to use ([what is asked and what is known so far](news-attention.md)). It runs at 01:30 UTC in a small container of its own, beside the running site: it holds no keys, reads no archive, costs nothing, and visitors see nothing of it. It ends before the 03:00 backup and the daily ingestion.

```bash
deploy/aws/site.sh news-trial plan
```

This shows the request a night would send, without sending it. `news-trial-on` starts the trial, `news-trial report` shows what each night got and, after the seventh, whether it passed (six usable nights of seven), and `news-trial-off` switches it off. A night the server was down is not counted: the trial runs until it has asked on seven nights. It then stops asking by itself. A replaced server does not keep the switch.

## Weekly news history

The nightly run can read GDELT's daily news files for the weekly news history ([design and limits](news-attention.md#the-weekly-history)). It is off until you switch it on, and only Karim's yes starts it:

```bash
deploy/aws/site.sh news-on
```

`news-on` also shows the Oil and Gas pages' news meter at once, and `news-off` stops the reading and takes the meter down at once (an empty `/data/public/news-attention.json`); the history stays in `/data/index/news-attention.json`, beside the bundles. The meter's copy of the setting is `/data/index/news-meter-on.json`, which every publish reads (a switch, a rollback, a start of the site) and every nightly run writes again from the parameter; without it the meter is off, so a history copied onto the server shows nothing until `news-on`. When on, each run reads at most 10 files of about 15 to 44 MB, one at a time, deleting each once it is counted (about 180 MB a week), with five seconds between requests. It reads the last complete week, Monday to Sunday, and retries days of the three weeks before that could not be read. It reads Brent and Henry Hub prices from the archive without writing to it. Whatever goes wrong is a notice in the step's detail, never a failed or partial run. The API is stopped during the run, so the step's memory (under 50 MB for the largest file on the Mac) does not compete with the site. A replaced server keeps the setting (it is a parameter), but not the history file.

## When something fails

What visitors see in each case, and what to do. Each case was rehearsed on a local copy on 2026-12-23. The details are in [the rehearsal](rehearsal.md), not on the server. Open the site first in every case. Home, the Energy pages, the Explorer and Latest changes come from the web server's own files, so if they load, the web server is fine.

| What happened | What visitors see | What to do |
| --- | --- | --- |
| **A quiet night** (no email) | The sections say "Nothing new" with the night's check. | Nothing. |
| **A page could not be read again** (email: succeeded with a notice, naming the page) | Everything is current. The copy collected earlier is still shown. | Open the page. If the publisher took it down or cut it on purpose, nothing: the notice comes back on Mondays until the page is too old to be read again. |
| **A publisher may have changed its page** (email: succeeded with a notice, such as "has given nothing published after" a day, or fewer files than usual) | Everything collected is shown. Something newer may be missing. | Open the publisher's page. If it shows a release this site lacks, the collector needs a fix. If the publisher really was quiet, nothing: the notice comes back on Mondays until it releases again. |
| **A source failed alone** (email: partial, naming the source) | The index switched. The sections that rest on that source say "Partly updated" or "Partly checked"; the rest are current. | Nothing if it is one night: the next night collects from the source's checkpoint. If the same source fails three nights running, read the error in the email. A key that is missing, such as `EIA_API_KEY is not set`, needs `deploy/aws/site.sh secrets`. |
| **A failed night** (email: failed, with the step and the reason) | Yesterday's pages, which say "Update failed. This is the last good version." | Fix what the email names: disk space, a growth limit (see [Daily ingestion](#daily-ingestion)), the spend cap or a check. Then either wait for the next night or run `deploy/aws/site.sh daily-run` (the spend cap applies). |
| **A run that was killed** (email with its exit status; 137 is out of memory) | Pages keep the last complete publication. After 36 hours without a check, they say the sections are late. | `deploy/aws/site.sh status`. If the run had switched the bundle but not published, the next start publishes it, so run `deploy/aws/site.sh restart` (not during a run). The dashboard shows the step it was killed in and the memory of the steps before it. Two kills in a row in the same step: switch the nightly run off (`daily-off`) and look at that step's memory before switching it on again. |
| **A run did not start for want of room** (email: skipped, the data disk is too full) | Yesterday's pages. After 36 hours without a check, they say the sections are late. | [When a disk is getting full](#when-a-disk-is-getting-full). The next night starts by itself once there is room. |
| **A disk is getting full** (email: the server's disk is getting full, with the MB left) | Nothing yet. | [When a disk is getting full](#when-a-disk-is-getting-full). The data disk usually still has room for the next night. |
| **No night ran** (morning email from the 08:30 check) | Pages are unchanged, then late after 36 hours. | `deploy/aws/site.sh status`. A replaced server needs `daily-on` again. Otherwise run `deploy/aws/site.sh daily-run`. |
| **The API does not start** (after a run, a deploy or a rollback; `SiteDown` emails about 16 minutes later) | Pages work. The Research Assistant, Shared Research and investigations say they cannot be reached. Investigations on the Explorer and Latest changes say "Investigations cannot be reached right now." | Follow **When the site is down** in [Alerts](#alerts-when-the-site-is-down). `sudo journalctl -u rag-assistant -n 50` on the server shows why. `deploy/aws/site.sh restart` recovers a start that was cut off. After a deploy, `deploy/aws/site.sh rollback`; after a new bundle, `deploy/aws/site.sh rollback-bundle`. |
| **The index or its files look wrong** | A section shows data that does not belong there. | `deploy/aws/site.sh rollback-bundle`. Pages already open keep what they have until they reload, then say "Earlier version". The status file and briefings do not move. Run it again to undo it. |
| **Damaged archive** | Nothing at first; the next nights fail their checks. | [Restoring the archive](#restoring-the-archive). The pages do not change. The next night serves an index built from the restored copy. |
| **Lost runs, feedback or briefings** | Shared answers or briefings are missing. | [Daily backup](#daily-backup): `restore.sh DAY`, then repeat at once every briefing correction or withdrawal made after that day. |
| **A publisher objects to a series** | The series as usual, until it is switched off. | `deploy/aws/site.sh series off ID` (see [Taking a data series off the site](#taking-a-data-series-off-the-site)). It takes effect in under a minute, in every kept publication, briefing and meter week. A rollback, a night or a start does not bring it back. |
| **Something is public that should not be** | Whatever it is, until it is taken down. | Take it down first: `series off`, `headlines off`, `news-off` or `briefings withdraw`, whichever covers it. Then check the folder (below). |

### When a disk is getting full

A full data disk stops the nightly run, and on a disk that is completely full every question fails too, because its answer cannot be saved; the pages stay up. A full system disk stops deploys. So the server emails you while there is still room, at most once a day for each disk:

| Disk | Emails below | While a run, a deploy or a restart is going |
| --- | --- | --- |
| Data disk (`/data`) | What a run needs, worked out from the size of the index, and 2,000 MB more: about 11 GB in December 2026 | 1,000 MB |
| System disk (`/`) | 2,000 MB; a deploy takes about 1.2 GB until it removes the older images | 500 MB |

The lower limits keep a normal night quiet, since a run takes about 8.5 GB for a while and gives it back. The dashboard shows the least room each step of the last runs left. A run that would not fit does not start, and emails you that too.

Look first (`aws ssm start-session --target SERVER_ID`): `df -h / /data` for the room left, then `sudo du -xh --max-depth=2 /data | sort -h | tail -n 20` for what takes it.

1. **Data disk, something that should not be there.** The folders below are safe to delete once you no longer need to go back to them; nothing deletes them by itself. Check what a folder is before you delete it.
   - `/data/archive/replaced-TIME/`, `/data/runs/replaced-TIME/`, `/data/archive/briefings-replaced-TIME/` and `/data/index/briefings-replaced-TIME/`: what a restore moved aside.
   - `/data/archive/upgrade-DAY/`: the archive as it was before an upgrade.
   - `/data/store/` and `/data/index/.incoming-*`: a bundle's download that was cut off. Not while a deploy or a restart is going.
2. **Data disk, the index has grown.** Enlarge the disk. 20 GB more cost about $1.70 a month, and a disk cannot be made smaller again. Set `DataVolumeSize` as in step 1 of the nightly run's [steps](#daily-ingestion), with `--no-execute-changeset` added first: that shows what would change and changes nothing. The data disk should be listed as modified, and nothing as replaced, above all not the server. Then run it without that option, and `deploy/aws/site.sh grow-disk` a few minutes later.
3. **System disk.** `sudo docker system df` shows what the images take. Each start deletes images that nothing uses, so old ones there mean that a start was cut off: `deploy/aws/site.sh restart` (not during a run) cleans up.

**Checking the public folder.** `python -m scripts.deploy audit --root DIR --public DIR --private DIR` lists every file a visitor can fetch that does not belong to a listed feature, every series held without a registry entry, permission or credit, and the trial briefings, unapproved events, named forecasters' rows, Bank of England minutes and keys it can find ([what it checks, and what it cannot](rehearsal.md#what-may-be-public)). It changes nothing. It exits 1 and prints one line per problem; a key in a line is replaced and unexpected long names are cut, so no key's value is printed. It also lists headlines, the news meter or a withdrawn briefing's text still public after a decision took them down. A wrong folder, a public folder with no publication pointer and a private draft that cannot be read fail; without `--private` trial briefings are not looked for. After the forecast files are taken down on purpose, it fails with `forecasts/current.json: is missing, so no publication is served`; that is expected until they are published again. The passing line says how many files were checked. The command is not wired into `site.sh` yet. On the server it would run as `series.sh` runs its commands, in a container of its own beside the site:

```bash
docker compose run --rm --no-deps -T api python -m scripts.deploy audit --root /srv/rag/index --public /srv/public --private /srv/rag/archive/briefings
```

Check the container's mount of the private briefing store before relying on `--private`. That container, like `series.sh`'s, starts without the provider keys, so the rule that finds a key by its value finds nothing there: pass the keys into it, or rely on the rules by form and by field name. That run, and every failure above on the real server, belong to the final readiness check (ticket I3), which needs your yes.

## Going public

Until you choose to, the site stays private: the template's `SiteDomain` parameter is empty, no port is open, and only the tunnel reaches it. Everything for going public is already in the template and on the server, so it is one stack update plus one DNS record.

**The pieces, in plain words.**

- **Domain**: the name visitors type, such as `askenergy.example`. You buy it from a *registrar* (a domain shop) for about $10 to $15 a year; it is not an AWS charge.
- **DNS record**: the internet's address book entry that says "this name is at this address". You add one *A record* at your registrar (its DNS is free), pointing the name at the server's fixed address.
- **Fixed address (Elastic IP)**: today the server's public address changes when it is stopped and started, which would break the A record. With a domain, the stack gives it an address that stays. It costs the same $0.005 an hour as the address it replaces while the server runs; unlike that one, it is also charged (about $3.65 a month) while the server is stopped, until the stack is deleted.
- **Open ports**: port 443 is HTTPS, the site itself. Port 80 is plain HTTP: Caddy answers it only with a redirect to HTTPS, and the certificate authority uses it to check that you control the name. Both open together with the domain; SSH stays closed and you keep using Session Manager.
- **Certificate**: what lets browsers show the padlock. Caddy, the proxy in front of the API, gets one free from Let's Encrypt on its first start under the name and renews it by itself about every two months. Nothing to buy or renew.

**Your steps**, when you decide. Do 2 to 4 in one sitting: from step 2 until the restart in step 4, the ports are open while the proxy still serves the site on plain HTTP at the bare address (visitor limits and the daily spend cap apply as always).

1. Buy the domain at a registrar.
2. Update the stack with the template and set the parameter `SiteDomain` to the name (lowercase, no `https://`), keeping every other parameter. Preview the change set first: it should add only `WebIn`, `SecureWebIn`, `PublicAddress` and `SiteDomainName`, and change nothing else.
3. Copy the stack's new `PublicAddress` output. At the registrar, add an A record for the name (host `@`) with that address. A new record usually works within minutes.
4. Restart the site so the proxy and the heartbeat learn the name. Caddy then gets the certificate, which needs the A record from step 3 to be in place (it keeps retrying if not, more slowly each time).
   ```bash
   deploy/aws/site.sh restart
   ```
   The heartbeat now checks `https://NAME/api/health` on the server itself, certificate included, so until the certificate arrives it counts nothing and `SiteDown` may email you; it clears once it does.
5. Open `https://NAME` from a phone and a laptop, and check that `http://NAME` takes you there.

Once public, the tunnel no longer shows the site: the proxy answers only to the domain's name. Use `https://NAME`.

**Going private again**: set `SiteDomain` back to empty and update the stack. The ports close and the fixed address is released, which leaves the running server without any public address, so it can no longer reach the model APIs or AWS. Stop and start the server in the EC2 console (the data disk is kept): it comes back with a new changing address, and the site starts on plain HTTP behind the tunnel, as before. Delete the A record at the registrar. A later domain gets a different fixed address.

## Checks after the first deploy

- The page opens through the tunnel and a question is answered end to end.
- While `SiteDomain` is empty, nothing answers from the internet: the security group has no inbound rule (`aws ec2 describe-security-groups`), so the server's public address answers on no port.
- Keys are absent from the repo, the images (`docker history`, `docker inspect`) and the container logs (`docker compose logs` on the server, through `aws ssm start-session`).
- A merge to `main` that changes the site is live without manual steps; a deliberately broken image fails the `Deploy` run and the previous version is serving afterwards; `rollback` is tried once.
- A backup appears in the bucket's `backups/` folder, and `restore.sh` of that day brings back saved runs and feedback.
- `site.sh bundle` puts a new bundle live and `rollback-bundle` goes back to the previous one, each tried once; the health check fails only while the API reloads, and `rollback-bundle` sends no down email.
- Stopping the API container emails you within about 16 minutes, and starting it again sends the "OK" email.
- Once public: `https://NAME` loads from a phone and a laptop, `http://NAME` redirects to it, the certificate is Let's Encrypt's, and stopping the API sends the `SiteDown` email as before.
- The served index is the bundle (`python -m scripts.deploy status --root /srv/rag/index` in the API container), with no Bank of England passages; the archive sits on the private disk and is only read by lookups that refuse non-public publishers.

## Stopping and deleting

- To pause the server bill, stop the instance in the EC2 console. You still pay for the disks while it is stopped (about $4 a month). While private, the address is given back on stop and a new one is assigned on start, which does not matter because nothing connects to it. Once public, the fixed address stays and costs about $3.65 a month while the server is stopped.
- Deleting the stack removes everything except the data disk and the bucket, which are kept because the disk holds the only copy of visitors' runs and feedback. Delete those two by hand only when you are sure you no longer need them.
