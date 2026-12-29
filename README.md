# repo-settings

Keeps the settings of every non-archived repository owned by `Crocmagnon` aligned with
[`settings.json`](settings.json). New repositories are picked up automatically: nothing to declare.

## How it works

- **Apply settings** runs on each push to `main`, every Monday and on demand (Actions tab → Run
  workflow), and fixes the drift with `sync.py --yes`. It fails, and GitHub mails it, only when a
  change cannot be applied.
- **Check drift** runs on each pull request, and on demand on any branch. It runs
  `sync.py --dry-run`, which prints every difference as `repo: key current → wanted`. On a pull
  request that is the plan to read before merging; on demand, any difference makes the run fail.

Both workflows use the `SETTINGS_TOKEN` secret: a fine-grained token on all `Crocmagnon`
repositories with *Administration: Read and write*. Renew it when it expires.

## Add a setting

Each top-level key of `settings.json` is a path under `/repos/{owner}/{repo}` of the GitHub API:

- `"repo"`: fields of [update a repository](https://docs.github.com/en/rest/repos/repos#update-a-repository),
  read with `GET` and written with `PATCH`, e.g. `"has_wiki": false`.
- Another key with an object, e.g. `"actions/permissions/workflow"`: read with `GET`, written
  with `PUT`.
- Another key with a boolean, e.g. `"vulnerability-alerts"`: an on/off feature, enabled with
  `PUT` and disabled with `DELETE`. Its state is read from `GET`, which answers either 204/404 or
  `{"enabled": …}`.

Then:

1. Add the setting to `settings.json`, on a branch.
2. Open a pull request and read the plan in the log of **Check drift**: it lists every repository
   the merge would change.
3. Merge into `main`: **Apply settings** runs and applies it.

The `SETTINGS_TOKEN` must carry the permission each endpoint asks for; all current ones need
*Administration*.

Only fields that the API returns when reading can be checked; a field it never returns shows up as
drift on every run. Nested objects such as `security_and_analysis` only list the keys to enforce;
when the API omits the whole object (it does for `security_and_analysis` on private repositories,
where the features are unavailable), the repository is skipped for it. `"repo"` fields that
private repositories cannot use on GitHub Free, which the API ignores without error, go in
`PUBLIC_ONLY` in `sync.py` (e.g. `allow_auto_merge`).

## Set by hand

GitHub exposes this setting in neither its REST nor its GraphQL API (checked on 2026-12-29), so
`sync.py` can neither apply it nor report its drift:

- **Auto-close issues with merged linked pull requests**: unticked, in Settings → General → Issues
  of each repository, new ones included, where pull requests are linked to issues. A pull request is
  linked to its issue as soon as it is opened, and its merge must not close an issue that still has
  steps to do.

Once the API has it (followed in
[terraform-provider-github#2636](https://github.com/integrations/terraform-provider-github/issues/2636)),
move it to `settings.json`.

## Dependabot

Not used: Renovate is enabled per repository instead, on purpose. Dependabot alerts are disabled
(`vulnerability-alerts`) to avoid notifications, and security updates are left off.

## Required CI

GitHub has no "all checks must pass" option: a ruleset names each check, and a check that never runs
blocks every merge. So each repository lists its own under `"overrides"`:

```json
"Crocmagnon/some-repo": {"required_checks": ["test", "lint"]}
```

The names are those shown on a pull request, matrix values included (`test (stable, ubuntu-latest)`).
Only list checks from GitHub Actions that run on every pull request, without `paths` filter.

`sync.py` takes the first ruleset that already requires checks and keeps its name and its other
rules, but resets everything else: target (the default branch), enforcement, bypass, required checks.
Without one, it creates `main: CI required`. Administrators can always bypass it (`gh pr merge --admin`, or a direct
push). A repository without `required_checks` is not looked at: removing the key does not remove the
ruleset, delete it on GitHub.

## Per-repository overrides

Every setting applies to every non-archived owned repository, forks included, unless
`settings.json` overrides it under `"overrides"`, keyed by full repository name. An override is
merged into the common settings, key by key:

```json
"overrides": {
  "Crocmagnon/some-repo": {
    "actions/permissions/workflow": {"can_approve_pull_request_reviews": true}
  }
}
```

An overridden value is enforced like any other: if it changes on GitHub, Apply settings puts it back.
There is no way to leave a common setting unmanaged for one repository.

## Run locally

```fish
GITHUB_TOKEN=(gh auth token) python3 sync.py --dry-run
python3 test_sync.py
```

Without `--dry-run`, `sync.py` asks for confirmation before applying; `--yes` skips it.
