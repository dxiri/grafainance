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


# --- Bond yield threshold rules --------------------------------------------
#
# The watched level and the watched series each appear in more than one place
# (Flux filter, threshold evaluator, summary text, and the scraper's
# YIELD_SERIES). Grafana cannot interpolate env vars into a rule's data.model,
# so these tests are what keeps the copies honest.

YIELD_RULES = {
    "gf-yield-threshold-breached": "critical",
    "gf-yield-threshold-approaching": "warning",
}
APPROACH_MARGIN = 0.25


def rule_by_uid(all_rules, uid):
    match = next((r for r in all_rules if r["uid"] == uid), None)
    assert match is not None, f"missing alert rule {uid!r}"
    return match


def threshold_of(rule):
    condition = next(n for n in rule["data"] if n["refId"] == rule["condition"])
    params = condition["model"]["conditions"][0]["evaluator"]["params"]
    return float(params[0])


def flux_series_set(rule):
    query = next(n["model"]["query"] for n in rule["data"] if n["model"].get("query"))
    match = re.search(r"set:\s*\[([^\]]*)\]", query)
    assert match, f"{rule['uid']}: no contains(set: [...]) found in Flux query"
    return tuple(re.findall(r'"([^"]+)"', match.group(1)))


def test_yield_rules_exist_with_expected_severities(all_rules):
    for uid, severity in YIELD_RULES.items():
        assert rule_by_uid(all_rules, uid)["labels"]["severity"] == severity


def test_approaching_threshold_sits_one_step_below_the_breach(all_rules):
    breach = threshold_of(rule_by_uid(all_rules, "gf-yield-threshold-breached"))
    approaching = threshold_of(rule_by_uid(all_rules, "gf-yield-threshold-approaching"))
    assert approaching < breach, "the warning must trigger before the critical"
    assert breach - approaching == pytest.approx(APPROACH_MARGIN)


def test_yield_rules_watch_exactly_the_scrapers_yield_series(all_rules):
    """Adding a yield to the scraper must also bring it under the alert."""
    import fred_series_scraper

    expected = set(fred_series_scraper.YIELD_SERIES)
    for uid in YIELD_RULES:
        actual = set(flux_series_set(rule_by_uid(all_rules, uid)))
        assert actual == expected, (
            f"{uid}: Flux set {sorted(actual)} != YIELD_SERIES {sorted(expected)}"
        )


def test_yield_rules_exclude_series_that_are_not_yield_levels(all_rules):
    """T10Y2Y is a spread that goes negative, VIXCLS an index, GDPNOW a growth
    forecast. None is comparable to a 6.75% yield threshold."""
    import fred_series_scraper

    for uid in YIELD_RULES:
        watched = set(flux_series_set(rule_by_uid(all_rules, uid)))
        assert watched.isdisjoint(set(fred_series_scraper.OTHER_SERIES))


def test_yield_summary_text_quotes_the_configured_thresholds(all_rules):
    """A stale number in the notification text is a real operational hazard."""
    breach = threshold_of(rule_by_uid(all_rules, "gf-yield-threshold-breached"))
    approaching = threshold_of(rule_by_uid(all_rules, "gf-yield-threshold-approaching"))

    breach_rule = rule_by_uid(all_rules, "gf-yield-threshold-breached")
    assert f"{breach}%" in breach_rule["annotations"]["summary"]
    assert f"{breach}%" in breach_rule["title"]

    approach_rule = rule_by_uid(all_rules, "gf-yield-threshold-approaching")
    summary = approach_rule["annotations"]["summary"]
    assert f"{approaching}%" in summary and f"{breach}%" in summary


def test_yield_rules_link_to_a_real_panel_on_the_macro_dashboard(all_rules, repo_root):
    import json

    dash = json.loads(
        (repo_root / "grafana/provisioning/dashboards/macro-yields.json").read_text()
    )
    panel_ids = {p.get("id") for p in dash["panels"]}

    for uid in YIELD_RULES:
        rule = rule_by_uid(all_rules, uid)
        assert rule["dashboardUid"] == dash["uid"]
        assert rule["panelId"] in panel_ids, (
            f"{uid}: panelId {rule['panelId']} not in {sorted(i for i in panel_ids if i)}"
        )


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
