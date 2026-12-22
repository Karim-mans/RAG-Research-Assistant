"""The AWS template and server files keep the promises the guide makes: nothing let in, a read-only server role,
no secret in the template, and keys never traced by the start script."""

from pathlib import Path
import unittest

import yaml

DEPLOY = Path(__file__).resolve().parents[1] / "deploy" / "aws"


class _TemplateLoader(yaml.SafeLoader):
    """Reads CloudFormation's short tags (!Ref, !Sub, ...) as plain values."""


def _tagged(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_mapping(node, deep=True)


_TemplateLoader.add_multi_constructor("!", _tagged)


def _template():
    return yaml.load((DEPLOY / "template.yaml").read_text(), Loader=_TemplateLoader)


def _resources(kind):
    return [r for r in _template()["Resources"].values() if r["Type"] == kind]


def _statements(role):
    return [statement for policy in role["Properties"]["Policies"]
            for statement in policy["PolicyDocument"]["Statement"]]


def _actions(statement):
    return [statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"]


class TemplateTests(unittest.TestCase):
    def test_nothing_is_let_in_until_the_site_has_a_domain(self):
        template = _template()
        self.assertEqual(template["Parameters"]["SiteDomain"]["Default"], "")
        self.assertEqual(template["Conditions"]["HasSiteDomain"], [["SiteDomain", ""]])
        for group in _resources("AWS::EC2::SecurityGroup"):
            self.assertNotIn("SecurityGroupIngress", group["Properties"])
        rules = _resources("AWS::EC2::SecurityGroupIngress")
        # Web ports only, and only with a domain: 80 for the certificate check and the redirect, 443 for the site.
        self.assertEqual(sorted((r["Properties"]["FromPort"], r["Properties"]["ToPort"]) for r in rules),
                         [(80, 80), (443, 443)])
        for rule in rules:
            self.assertEqual(rule["Condition"], "HasSiteDomain")
            self.assertEqual(rule["Properties"]["IpProtocol"], "tcp")

    def test_a_domain_gives_the_server_a_fixed_address_and_tells_it_its_name(self):
        (address,) = _resources("AWS::EC2::EIP")
        self.assertEqual(address["Condition"], "HasSiteDomain")
        self.assertEqual(address["Properties"]["InstanceId"], "Server")
        name = _template()["Resources"]["SiteDomainName"]
        self.assertEqual(name["Condition"], "HasSiteDomain")
        self.assertEqual(name["Properties"]["Name"], "${ParameterPrefix}/site-domain")
        self.assertEqual(name["Properties"]["Value"], "SiteDomain")
        start = (DEPLOY / "server" / "start.sh").read_text()
        self.assertIn('"$RAG_PARAMETERS/site-domain"', start)

    def test_the_server_role_only_reads(self):
        role = _template()["Resources"]["ServerRole"]
        actions = [action for statement in _statements(role) for action in _actions(statement)]
        reads = ("s3:Get", "s3:List", "ecr:Get", "ecr:BatchGet", "ecr:BatchCheck", "ssm:Get")
        self.assertTrue(actions)
        self.assertEqual(sorted(a for a in actions if not a.startswith(reads)),
                         ["cloudwatch:PutMetricData", "s3:PutObject", "sns:Publish", "ssm:PutParameter"])

    def test_the_server_emails_only_through_the_site_alerts_and_is_told_where_they_are(self):
        resources = _template()["Resources"]
        (statement,) = [s for s in _statements(resources["ServerRole"]) if "sns:Publish" in _actions(s)]
        self.assertEqual(statement["Resource"], "Alerts")
        topic = resources["AlertTopicName"]["Properties"]
        self.assertEqual((topic["Name"], topic["Type"], topic["Value"]), ("${ParameterPrefix}/alert-topic", "String", "Alerts"))
        self.assertIn('"$RAG_PARAMETERS/alert-topic"', (DEPLOY / "server" / "daily.sh").read_text())

    def test_the_server_records_only_which_bundle_it_serves_after_a_daily_run(self):
        (statement,) = [s for s in _statements(_template()["Resources"]["ServerRole"]) if "ssm:PutParameter" in _actions(s)]
        prefix = "arn:${AWS::Partition}:ssm:${AWS::Region}:${AWS::AccountId}:parameter${ParameterPrefix}"
        self.assertEqual(statement["Resource"], [f"{prefix}/bundle-version", f"{prefix}/previous-bundle-version"])
        # Otherwise the next start (start.sh) would switch back to the bundle the parameter names.
        self.assertIn("put_parameter bundle-version", (DEPLOY / "server" / "record-bundle.sh").read_text())

    def test_the_server_may_read_the_vector_store_uploaded_for_the_daily_run(self):
        (statement,) = [s for s in _statements(_template()["Resources"]["ServerRole"]) if _actions(s) == ["s3:GetObject"]]
        self.assertIn("${Bucket.Arn}/chroma/*", statement["Resource"])

    def test_the_server_writes_only_its_backups(self):
        (statement,) = [s for s in _statements(_template()["Resources"]["ServerRole"]) if "s3:PutObject" in _actions(s)]
        self.assertEqual(statement["Resource"], "${Bucket.Arn}/backups/*")
        backup = (DEPLOY / "server" / "backup.sh").read_text()
        self.assertIn('"s3://$RAG_BUCKET/backups/$day/runs.tar.gz"', backup)

    def test_backups_are_kept_a_week_and_a_missed_one_raises_an_alarm(self):
        resources = _template()["Resources"]
        rules = resources["Bucket"]["Properties"]["LifecycleConfiguration"]["Rules"]
        (rule,) = [r for r in rules if r.get("Prefix") == "backups/"]
        self.assertEqual(rule["ExpirationInDays"], 7)
        alarm = resources["BackupMissing"]["Properties"]
        self.assertIn(f"--namespace {alarm['Namespace']} --metric-name {alarm['MetricName']}",
                      (DEPLOY / "server" / "backup.sh").read_text())
        self.assertEqual(alarm["TreatMissingData"], "breaching")
        self.assertLessEqual(alarm["Period"] * alarm["EvaluationPeriods"], 27 * 3600)

    def test_the_server_reports_metrics_only_in_its_own_namespace(self):
        (statement,) = [s for s in _statements(_template()["Resources"]["ServerRole"])
                        if "cloudwatch:PutMetricData" in _actions(s)]
        self.assertEqual(statement["Condition"], {"StringEquals": {"cloudwatch:namespace": "RAGAssistant"}})

    def test_a_silent_server_raises_the_site_alarm_and_its_return_clears_it(self):
        resources = _template()["Resources"]
        alarm = resources["SiteDown"]["Properties"]
        heartbeat = (DEPLOY / "server" / "heartbeat.sh").read_text()
        self.assertIn(f"--namespace {alarm['Namespace']} --metric-name {alarm['MetricName']}", heartbeat)
        self.assertEqual(alarm["TreatMissingData"], "breaching")
        self.assertLessEqual(alarm["Period"] * alarm["EvaluationPeriods"], 15 * 60)
        for name in ("SiteDown", "BackupMissing", "ServerFailing"):
            self.assertEqual(resources[name]["Properties"]["AlarmActions"], ["Alerts"])
            self.assertEqual(resources[name]["Properties"]["OKActions"], ["Alerts"])

    def test_only_github_runs_on_main_of_this_repository_may_deploy(self):
        trust = _template()["Resources"]["DeployRole"]["Properties"]["AssumeRolePolicyDocument"]["Statement"]
        (statement,) = trust
        self.assertEqual(statement["Action"], "sts:AssumeRoleWithWebIdentity")
        conditions = statement["Condition"]["StringEquals"]
        self.assertEqual(conditions["token.actions.githubusercontent.com:aud"], "sts.amazonaws.com")
        # Exact match: no wildcard, so a pull request or another branch cannot take the role.
        self.assertEqual(conditions["token.actions.githubusercontent.com:sub"],
                         "repo:${GitHubRepository}:ref:refs/heads/main")
        self.assertNotIn("StringLike", statement["Condition"])
        # GitHub's token names the repository with its owner's and its own ID, not by name alone.
        self.assertRegex(_template()["Parameters"]["GitHubRepository"]["Default"], r"^[^/@]+@[0-9]+/[^/@]+@[0-9]+$")

    def test_the_deploy_role_cannot_read_keys_or_data(self):
        statements = _statements(_template()["Resources"]["DeployRole"])
        actions = [action for statement in statements for action in _actions(statement)]
        self.assertFalse([a for a in actions if a.startswith(("s3:Get", "s3:List", "s3:Delete")) or "*" in a])
        parameters = [statement["Resource"] for statement in statements
                      if any(a.startswith("ssm:") and "Parameter" in a for a in _actions(statement))]
        self.assertEqual(len(parameters), 1)
        self.assertTrue(all(r.endswith(("/image-tag", "/previous-image-tag")) for r in parameters[0]))
        (commands,) = [statement["Resource"] for statement in statements if "ssm:SendCommand" in _actions(statement)]
        self.assertFalse([r for r in commands if "AWS-RunShellScript" in r])
        self.assertTrue(any(r.endswith("document/${RestartSite}") for r in commands))
        writes = [statement["Resource"] for statement in statements if "s3:PutObject" in _actions(statement)]
        self.assertEqual(writes, ["${Bucket.Arn}/server/*"])

    def test_no_secret_is_a_template_parameter(self):
        names = [name.lower() for name in _template()["Parameters"]]
        self.assertEqual([n for n in names if "key" in n or "secret" in n or "password" in n], [])

    def test_the_data_disk_and_bucket_survive_deletion(self):
        for kind in ("AWS::EC2::Volume", "AWS::S3::Bucket"):
            for resource in _resources(kind):
                self.assertEqual(resource["DeletionPolicy"], "Retain")


class DeployWorkflowTests(unittest.TestCase):
    def test_github_deploys_main_only_after_its_tests_pass_and_signs_in_without_a_stored_key(self):
        text = (DEPLOY.parents[1] / ".github" / "workflows" / "deploy.yml").read_text()
        workflow = yaml.safe_load(text)
        trigger = workflow[True]["workflow_run"]  # YAML reads the key "on" as True.
        self.assertEqual((trigger["workflows"], trigger["branches"]), (["Tests and releases"], ["main"]))
        self.assertIn("conclusion == 'success'", workflow["jobs"]["deploy"]["if"])
        self.assertEqual(workflow["permissions"]["id-token"], "write")
        self.assertNotIn("secrets.", text)
        self.assertFalse(workflow["concurrency"]["cancel-in-progress"])


class ServerFileTests(unittest.TestCase):
    def test_the_start_script_does_not_trace_commands(self):
        # With tracing on, the shell would print each key as it is read from Parameter Store.
        script = (DEPLOY / "server" / "start.sh").read_text()
        self.assertNotIn("set -x", script)
        self.assertNotRegex(script, r"set -\w*x")

    def test_the_timers_are_installed_before_the_start_script_can_wait_on_anything(self):
        script = (DEPLOY / "server" / "start.sh").read_text()
        self.assertLess(script.index('systemctl enable --now'), script.index("parameter image-tag"))
        for timer in (DEPLOY / "server").glob("rag-*.timer"):
            self.assertTrue((DEPLOY / "server" / f"{timer.stem}.service").exists())

    def test_the_start_script_tells_the_proxy_and_the_heartbeat_the_domain(self):
        start = (DEPLOY / "server" / "start.sh").read_text()
        heartbeat = (DEPLOY / "server" / "heartbeat.sh").read_text()
        self.assertIn("/opt/rag/site-domain", start)
        self.assertIn("${RAG_SITE_DOMAIN_FILE:-/opt/rag/site-domain}", heartbeat)
        self.assertIn("export SITE_ADDRESS", start)
        self.assertLess(start.index("export SITE_ADDRESS"), start.index("docker compose up"))

    def test_ssh_is_switched_off_before_the_start_script_can_wait_on_anything(self):
        # The server is reached through Session Manager; sshd would be a login only the firewall keeps shut.
        script = (DEPLOY / "server" / "start.sh").read_text()
        self.assertIn("systemctl mask --now sshd.service", script)
        self.assertLess(script.index("systemctl mask --now sshd.service"), script.index("parameter image-tag"))

    def test_the_api_stops_before_a_new_bundle_is_installed(self):
        # The install unpacks about 4 GB; beside the running API a 2 GB server runs out of memory.
        script = (DEPLOY / "server" / "start.sh").read_text()
        self.assertLess(script.index("docker compose stop api"), script.index("scripts.deploy install"))
        self.assertLess(script.index('rm -rf "${data:?}"/index/.incoming-*'), script.index("bundle.tar"))

    def test_the_pages_files_are_published_from_the_chosen_bundle_before_the_site_starts(self):
        script = (DEPLOY / "server" / "start.sh").read_text()
        publish = script.index("scripts.deploy publish --root /srv/rag/index --public /srv/public")
        self.assertLess(script.index("scripts.deploy install"), publish)
        self.assertLess(publish, script.index("docker compose up"))
        # With no earlier files to fall back on, the start fails, so a deploy goes back to the release before.
        self.assertIn('[ -s "$data/public/forecasts/current.json" ]', script[publish:script.index("docker compose up")])
        # The switch and the install leave publishing to that step: one that failed inside them would stop the start
        # after the switch, and the retry, seeing nothing to switch, would leave the API on its old bundle.
        for command in ("scripts.deploy switch", "scripts.deploy install"):
            before = script[:script.index(command)]
            self.assertIn("-e RAG_API_PUBLIC_DIR= api", before[before.rindex("docker compose run"):])

    def test_the_mark_of_a_killed_nightly_run_is_cleared_before_the_start_script_can_wait_on_anything(self):
        script = (DEPLOY / "server" / "start.sh").read_text()
        clear = script.index('rm -f "$data/public/paused"')
        self.assertLess(script.index("--not-restarting"), clear)
        self.assertLess(clear, script.index("parameter image-tag"))

    def test_the_web_server_sees_the_public_folder_and_nothing_else_of_the_data_disk(self):
        services = yaml.safe_load((DEPLOY.parent / "compose.yaml").read_text())["services"]
        shared = "${RAG_PUBLIC:-rag-public}:/srv/public"
        self.assertEqual(services["proxy"]["volumes"], [f"{shared}:ro", "caddy-data:/data", "caddy-config:/config"])
        self.assertIn(shared, services["api"]["volumes"])
        self.assertEqual(services["api"]["environment"]["RAG_API_PUBLIC_DIR"], "/srv/public")
        for script in ("start.sh", "daily.sh"):  # the folder itself, not a volume Docker would make
            self.assertIn("RAG_PUBLIC=$data/public", (DEPLOY / "server" / script).read_text())

    def test_only_the_running_and_the_rollback_images_are_kept(self):
        # Each deploy pulls about 1.2 GB onto a 16 GB system disk; a dangling-only prune let it fill (2026-12-15).
        script = (DEPLOY / "server" / "start.sh").read_text()
        self.assertIn("previous-image-tag", script)
        self.assertRegex(script, r"docker rmi")
        self.assertLess(script.index("docker compose up"), script.index("docker rmi"))

    def test_the_server_publishes_only_the_web_ports_and_builds_nothing(self):
        text = (DEPLOY / "server" / "compose.server.yaml").read_text()
        self.assertIn('ports: !override\n      - "80:80"\n      - "443:443"\n', text)
        self.assertEqual(text.count("build: !reset null"), 2)


if __name__ == "__main__":
    unittest.main()
