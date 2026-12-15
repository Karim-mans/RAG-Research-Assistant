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


class TemplateTests(unittest.TestCase):
    def test_nothing_is_let_in(self):
        for group in _resources("AWS::EC2::SecurityGroup"):
            self.assertNotIn("SecurityGroupIngress", group["Properties"])
        self.assertEqual(_resources("AWS::EC2::SecurityGroupIngress"), [])

    def test_the_server_role_only_reads(self):
        (role,) = _resources("AWS::IAM::Role")
        actions = [action for policy in role["Properties"]["Policies"]
                   for statement in policy["PolicyDocument"]["Statement"]
                   for action in ([statement["Action"]] if isinstance(statement["Action"], str)
                                  else statement["Action"])]
        reads = ("s3:Get", "s3:List", "ecr:Get", "ecr:BatchGet", "ecr:BatchCheck", "ssm:Get")
        self.assertTrue(actions)
        self.assertEqual([a for a in actions if not a.startswith(reads)], [])

    def test_no_secret_is_a_template_parameter(self):
        names = [name.lower() for name in _template()["Parameters"]]
        self.assertEqual([n for n in names if "key" in n or "secret" in n or "password" in n], [])

    def test_the_data_disk_and_bucket_survive_deletion(self):
        for kind in ("AWS::EC2::Volume", "AWS::S3::Bucket"):
            for resource in _resources(kind):
                self.assertEqual(resource["DeletionPolicy"], "Retain")


class ServerFileTests(unittest.TestCase):
    def test_the_start_script_does_not_trace_commands(self):
        # With tracing on, the shell would print each key as it is read from Parameter Store.
        script = (DEPLOY / "server" / "start.sh").read_text()
        self.assertNotIn("set -x", script)
        self.assertNotRegex(script, r"set -\w*x")

    def test_the_server_publishes_only_port_80_and_builds_nothing(self):
        text = (DEPLOY / "server" / "compose.server.yaml").read_text()
        self.assertIn('ports: !override\n      - "80:80"\n', text)
        self.assertEqual(text.count("build: !reset null"), 2)


if __name__ == "__main__":
    unittest.main()
