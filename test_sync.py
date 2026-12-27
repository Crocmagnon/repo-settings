import sync
from sync import comparable, contexts, diff, flat, merge, required_checks_call, wanted_ruleset


def test_diff():
    wanted = {"delete_branch_on_merge": True, "has_wiki": False}
    assert diff({"delete_branch_on_merge": True, "has_wiki": False}, wanted) == {}
    assert diff({"delete_branch_on_merge": False, "has_wiki": False}, wanted) == {"delete_branch_on_merge": True}
    # A field missing from the API response counts as drift.
    assert diff({}, wanted) == wanted


def test_diff_nested():
    wanted = {"sa": {"push": {"status": "enabled"}, "scan": {"status": "enabled"}}}
    current = {"sa": {"push": {"status": "disabled"}, "scan": {"status": "enabled"}, "other": {"status": "x"}}}
    assert diff(current, wanted) == {"sa": {"push": {"status": "enabled"}}}
    assert diff({"sa": {"push": {"status": "enabled"}, "scan": {"status": "enabled"}}}, wanted) == {}
    # A missing nested object means the feature is unavailable, not drift.
    assert diff({}, wanted) == {}


def test_flat():
    assert dict(flat({"a": 1, "b": {"c": {"d": 2}}})) == {"a": 1, "b.c.d": 2}


def test_merge():
    base = {"repo": {"a": 1, "b": 2}, "wf": {"x": "read", "y": False}, "t": True}
    extra = {"wf": {"y": True}, "t": False}
    assert merge(base, extra) == {"repo": {"a": 1, "b": 2}, "wf": {"x": "read", "y": True}, "t": False}
    assert base["wf"] == {"x": "read", "y": False}


def test_wanted_ruleset_new():
    ruleset = wanted_ruleset(None, ["test", "nix"])
    assert contexts(ruleset["rules"]) == ["nix", "test"]
    assert ruleset["bypass_actors"] == [{"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"}]


def test_wanted_ruleset_keeps_name_and_other_rules():
    found = {**wanted_ruleset(None, ["old"]), "id": 1, "name": "mine"}
    found["rules"] = [{"type": "deletion"}, *found["rules"]]
    ruleset = wanted_ruleset(found, ["new"])
    assert ruleset["name"] == "mine"
    assert {"type": "deletion"} in ruleset["rules"]
    assert contexts(ruleset["rules"]) == ["new"]


def test_comparable():
    want = wanted_ruleset(None, ["a", "b"])
    from_api = {**want, "id": 1, "rules": wanted_ruleset(None, ["a", "b"])["rules"]}
    from_api["rules"][0]["parameters"]["required_status_checks"].reverse()
    assert comparable(from_api) == comparable(want)
    assert comparable({**want, "enforcement": "disabled"}) != comparable(want)
    assert comparable({**want, "bypass_actors": []}) != comparable(want)
    assert comparable(wanted_ruleset(None, ["a"])) != comparable(want)


def test_required_checks_call():
    def call(rulesets, checks):
        def fake(method, url, token):
            if "?" in url:
                return [{"id": i} for i in rulesets], None
            return rulesets[int(url.rsplit("/", 1)[1])], None

        real, sync.request = sync.request, fake
        try:
            return required_checks_call("repo", "token", checks)
        finally:
            sync.request = real

    other = {"id": 1, "name": "other", "rules": [{"type": "deletion"}]}
    drift, (method, url, _) = call({1: other}, ["test"])
    assert (method, url, drift) == ("POST", "repo/rulesets", {"ruleset": (None, ["test"])})

    mine = {**wanted_ruleset(None, ["test"]), "id": 2}
    assert call({1: other, 2: mine}, ["test"])[0] == {}

    drift, (method, url, _) = call({1: other, 2: {**mine, "bypass_actors": []}}, ["test"])
    assert (method, url) == ("PUT", "repo/rulesets/2")
    assert drift == {"bypass_actors": ([], mine["bypass_actors"])}


if __name__ == "__main__":
    test_diff()
    test_diff_nested()
    test_flat()
    test_merge()
    test_wanted_ruleset_new()
    test_wanted_ruleset_keeps_name_and_other_rules()
    test_comparable()
    test_required_checks_call()
    print("ok")
