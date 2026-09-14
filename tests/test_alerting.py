"""Structural checks on the provisioned alerting config.

These rules cannot be validated by Grafana until it boots, and a malformed
file makes Grafana skip alerting provisioning with only a log line — which
would silently leave the project with no alerts at all. These tests are the
substitute for that missing feedback loop.
"""

import re

import pytest
import yaml

ALERTING_DIR = "grafana/provisioning/alerting"

# Grafana constraint: uid is <=40 chars of letters, numbers, hyphen, underscore.
UID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
VALID_NO_DATA = {"NoData", "Alerting", "OK"}
VALID_EXEC_ERR = {"Error", "Alerting", "OK"}


@pytest.fixture(scope="module")
def rules(repo_root):
    return yaml.safe_load((repo_root / ALERTING_DIR / "rules.yml").read_text())


@pytest.fixture(scope="module")
def contact_points(repo_root):
    return yaml.safe_load((repo_root / ALERTING_DIR / "contact-points.yml").read_text())


@pytest.fixture(scope="module")
def policies(repo_root):
    return yaml.safe_load((repo_root / ALERTING_DIR / "notification-policies.yml").read_text())


@pytest.fixture(scope="module")
def all_rules(rules):
    return [rule for group in rules["groups"] for rule in group["rules"]]


def test_files_declare_api_version(rules, contact_points, policies):
    for doc in (rules, contact_points, policies):
        assert doc["apiVersion"] == 1


def test_rule_uids_are_unique_and_valid(all_rules):
    uids = [rule["uid"] for rule in all_rules]
    assert len(uids) == len(set(uids)), "duplicate alert rule uid"
    for uid in uids:
        assert UID_RE.match(uid), f"invalid uid for Grafana: {uid!r}"


def test_rules_have_required_fields(all_rules):
    for rule in all_rules:
        for field in ("uid", "title", "condition", "for", "data"):
            assert field in rule, f"{rule.get('uid')}: missing required field {field!r}"
        assert rule["noDataState"] in VALID_NO_DATA
        assert rule["execErrState"] in VALID_EXEC_ERR
        assert rule["labels"]["severity"] in {"critical", "warning"}
        assert rule["annotations"].get("summary")


def test_condition_refers_to_an_existing_node(all_rules):
    for rule in all_rules:
        ref_ids = {node["refId"] for node in rule["data"]}
        assert rule["condition"] in ref_ids, (
            f"{rule['uid']}: condition {rule['condition']!r} not in {sorted(ref_ids)}"
        )


def test_expression_nodes_chain_to_a_real_query(all_rules):
    """Each reduce/threshold node must reference a refId defined earlier."""
    for rule in all_rules:
        seen = set()
        for node in rule["data"]:
            model = node["model"]
            upstream = model.get("expression")
            if node["datasourceUid"] == "__expr__" and model.get("type") != "math":
                assert upstream in seen, (
                    f"{rule['uid']}/{node['refId']}: references unknown refId {upstream!r}"
                )
            seen.add(node["refId"])


def test_query_bucket_matches_env_example(repo_root, all_rules):
    """Grafana does not interpolate env vars inside data.model, so the bucket
    is hardcoded in every Flux query. Catch it drifting from .env.example."""
    env_example = (repo_root / ".env.example").read_text()
    match = re.search(r"^INFLUXDB_BUCKET=(.+)$", env_example, re.MULTILINE)
    assert match, "INFLUXDB_BUCKET not found in .env.example"
    bucket = match.group(1).strip()

    for rule in all_rules:
        for node in rule["data"]:
            query = node["model"].get("query")
            if not query:
                continue
            assert f'from(bucket: "{bucket}")' in query, (
                f"{rule['uid']}: Flux query does not use bucket {bucket!r}"
            )


def test_no_env_var_placeholders_in_query_models(all_rules):
    """Env interpolation is unsupported in data.model — a $VAR here would be
    passed to InfluxDB literally and the rule would silently never fire."""
    for rule in all_rules:
        for node in rule["data"]:
            query = node["model"].get("query", "")
            assert "$" not in query, f"{rule['uid']}: env placeholder in query model"


def test_policies_reference_defined_contact_points(contact_points, policies):
    defined = {cp["name"] for cp in contact_points["contactPoints"]}

    def check(policy):
        assert policy["receiver"] in defined, (
            f"policy routes to undefined contact point {policy['receiver']!r}"
        )
        for child in policy.get("routes", []):
            check(child)

    for policy in policies["policies"]:
        check(policy)


def test_every_severity_has_a_route(policies):
    """A severity with no matching child route silently falls through to the
    root policy's repeat interval, which is not what the tree implies."""
    root = policies["policies"][0]
    routed = {
        matcher[2]
        for child in root.get("routes", [])
        for matcher in child.get("object_matchers", [])
        if matcher[0] == "severity"
    }
    assert {"critical", "warning"} <= routed


def test_critical_alerts_repeat_more_often_than_warnings(policies):
    root = policies["policies"][0]
    intervals = {
        matcher[2]: child["repeat_interval"]
        for child in root.get("routes", [])
        for matcher in child.get("object_matchers", [])
        if matcher[0] == "severity"
    }
    assert intervals["critical"] == "1h"
    assert intervals["warning"] == "6h"
