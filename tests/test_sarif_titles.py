"""Regression tests: SARIF results become readable, package-aware findings."""

import json

from core.scanner_parsers import parse_scanner_output


def _sarif(results, rules=None, tool="Trivy"):
    return json.dumps(
        {
            "version": "2.1.0",
            "runs": [
                {
                    "tool": {"driver": {"name": tool, "rules": rules or []}},
                    "results": results,
                }
            ],
        }
    )


def _norm(doc):
    return parse_scanner_output(
        content=doc.encode(), scanner_type="sarif", app_id="t", component="t"
    )


def test_trivy_package_message_becomes_cve_title():
    msg = (
        "Package: lodash\nInstalled Version: 4.17.15\nVulnerability CVE-2021-23337\n"
        "Severity: HIGH\nFixed Version: 4.17.21"
    )
    out = _norm(
        _sarif(
            [{"ruleId": "CVE-2021-23337", "level": "error", "message": {"text": msg}}]
        )
    )
    f = out[0]
    title = f.title if hasattr(f, "title") else f["title"]
    assert title == "CVE-2021-23337 in lodash 4.17.15"


def test_trivy_iac_uses_message_field():
    msg = (
        "Artifact: main.tf\nType: terraform\nVulnerability AVD-AWS-0086\n"
        "Severity: HIGH\nMessage: S3 bucket allows public ACLs"
    )
    out = _norm(
        _sarif([{"ruleId": "AVD-AWS-0086", "level": "error", "message": {"text": msg}}])
    )
    title = out[0].title if hasattr(out[0], "title") else out[0]["title"]
    assert title == "S3 bucket allows public ACLs"


def test_long_semgrep_message_shortened_without_crash():
    long_msg = "GitHub Actions step uses a mutable tag or branch reference. " + (
        "Pin it to a full commit SHA. " * 10
    )
    out = _norm(
        _sarif(
            [{"ruleId": "gha-pin", "level": "warning", "message": {"text": long_msg}}],
            tool="Semgrep",
        )
    )
    f = out[0]
    title = f.title if hasattr(f, "title") else f["title"]
    desc = f.description if hasattr(f, "description") else f["description"]
    assert title == "GitHub Actions step uses a mutable tag or branch reference."
    assert desc == long_msg.strip()
