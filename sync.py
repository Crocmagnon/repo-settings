#!/usr/bin/env python3
"""Align the settings of every non-archived repo owned by the token's user with settings.json."""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com"
# Unavailable on private repos with GitHub Free: the API silently ignores them there.
PUBLIC_ONLY = {"allow_auto_merge"}
GITHUB_ACTIONS_APP = 15368
ADMIN_ROLE = 5


def request(method, url, token, body=None, missing=False):
    req = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(req) as resp:
            link = resp.headers.get("Link", "")
            next_url = re.search(r'<([^>]+)>;\s*rel="next"', link)
            raw = resp.read()
            return json.loads(raw) if raw else {}, next_url and next_url.group(1)
    except urllib.error.HTTPError as e:
        if missing and e.code == 404:
            return None, None
        sys.exit(f"{method} {url} failed: {e.code} {e.read().decode()}")


def owned_repos(token):
    url = f"{API}/user/repos?affiliation=owner&per_page=100"
    while url:
        page, url = request("GET", url, token)
        yield from (r["full_name"] for r in page if not r["archived"])


def diff(current, wanted):
    changes = {}
    for k, v in wanted.items():
        if isinstance(v, dict):
            # A nested object is absent where the feature is unavailable, e.g.
            # security_and_analysis on private repos: skip it rather than report drift forever.
            if k in current and (sub := diff(current[k] or {}, v)):
                changes[k] = sub
        elif current.get(k) != v:
            changes[k] = v
    return changes


def merge(base, extra):
    out = dict(base)
    for k, v in extra.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def contexts(rules):
    return sorted(
        c["context"]
        for r in rules
        if r["type"] == "required_status_checks"
        for c in r["parameters"]["required_status_checks"]
    )


def wanted_ruleset(found, checks):
    """Return the ruleset requiring checks, keeping the name and the other rules of the one found."""
    rules = [r for r in found["rules"] if r["type"] != "required_status_checks"] if found else []
    rules.append({
        "type": "required_status_checks",
        "parameters": {
            "strict_required_status_checks_policy": False,
            "do_not_enforce_on_create": False,
            "required_status_checks": [
                {"context": c, "integration_id": GITHUB_ACTIONS_APP} for c in sorted(checks)
            ],
        },
    })
    return {
        "name": found["name"] if found else "main: CI required",
        "target": "branch",
        "enforcement": "active",
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        "bypass_actors": [
            {"actor_id": ADMIN_ROLE, "actor_type": "RepositoryRole", "bypass_mode": "always"}
        ],
        "rules": rules,
    }


def comparable(ruleset):
    """Drop what GitHub adds or reorders, so that equal rulesets compare equal."""
    out = {k: ruleset.get(k) for k in ("target", "enforcement", "conditions", "bypass_actors")}
    for r in ruleset["rules"]:
        params = dict(r.get("parameters", {}))
        if "required_status_checks" in params:
            params["required_status_checks"] = sorted(
                params["required_status_checks"], key=lambda c: c["context"]
            )
        out[r["type"]] = params
    return out


def required_checks_call(url, token, checks):
    """Return what drifts from checks being required on the default branch, and the call fixing it."""
    page, _ = request("GET", f"{url}/rulesets?includes_parents=false&per_page=100", token)
    rulesets = (request("GET", f"{url}/rulesets/{r['id']}", token)[0] for r in page)
    found = next((r for r in rulesets if contexts(r["rules"])), None)
    want = wanted_ruleset(found, checks)
    if not found:
        return {"ruleset": (None, sorted(checks))}, ("POST", f"{url}/rulesets", want)
    current, wanted = comparable(found), comparable(want)
    drift = {k: (current.get(k), v) for k, v in wanted.items() if current.get(k) != v}
    return drift, ("PUT", f"{url}/rulesets/{found['id']}", want)


def flat(d, prefix=""):
    for k, v in d.items():
        if isinstance(v, dict):
            yield from flat(v, f"{prefix}{k}.")
        else:
            yield f"{prefix}{k}", v


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="show the plan, exit 3 on drift")
    parser.add_argument("--yes", action="store_true", help="apply without asking")
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN") or sys.exit("GITHUB_TOKEN is not set")
    settings = json.loads((Path(__file__).parent / "settings.json").read_text())
    overrides = settings.pop("overrides", {})

    plan = {}
    for name in owned_repos(token):
        url = f"{API}/repos/{name}"
        # The list endpoint omits fields like delete_branch_on_merge, so fetch each repo.
        repo, _ = request("GET", url, token)
        calls = []
        for path, want in merge(settings, overrides.get(name, {})).items():
            if path == "repo":
                want = {k: v for k, v in want.items() if not (repo["private"] and k in PUBLIC_ONLY)}
                current, method, target, prefix = repo, "PATCH", url, ""
            elif path == "required_checks":
                drift, call = required_checks_call(url, token, want)
                for k, (old, new) in drift.items():
                    print(f"{name}: required_checks.{k} {json.dumps(old)} → {json.dumps(new)}")
                if drift:
                    calls.append(call)
                continue
            elif isinstance(want, bool):
                # A toggle answers 204/404 (vulnerability-alerts) or {"enabled": bool}.
                found, _ = request("GET", f"{url}/{path}", token, missing=True)
                enabled = found is not None and found.get("enabled", True)
                if enabled != want:
                    print(f"{name}: {path} {json.dumps(enabled)} → {json.dumps(want)}")
                    calls.append(("PUT" if want else "DELETE", f"{url}/{path}", {}))
                continue
            else:
                current, _ = request("GET", f"{url}/{path}", token)
                method, target, prefix = "PUT", f"{url}/{path}", f"{path}."
            if changes := diff(current, want):
                flat_current = dict(flat(current))
                for k, v in flat(changes):
                    print(f"{name}: {prefix}{k} {json.dumps(flat_current.get(k))} → {json.dumps(v)}")
                # PUT replaces the whole object: send all wanted fields, not only the changed ones.
                calls.append((method, target, changes if method == "PATCH" else want))
        if calls:
            plan[name] = calls

    if not plan:
        print("No drift.")
        return
    if args.dry_run:
        sys.exit(3)
    if not args.yes and input(f"Apply to {len(plan)} repos? [y/N] ").lower() != "y":
        sys.exit("Aborted.")
    for name, calls in plan.items():
        for method, target, body in calls:
            request(method, target, token, body)
        print(f"{name}: updated")


if __name__ == "__main__":
    main()
