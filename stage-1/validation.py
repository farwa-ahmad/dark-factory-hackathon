"""Wire types and request validation. No access to mutable fleet state."""
import json
import re
from functools import lru_cache


class Error(Exception):
    def __init__(self, status=422, code="validation_failed"):
        self.status = status
        self.code = code

    def response(self):
        return self.status, {"error": {"code": self.code, "message": self.code.replace("_", " ")}}


def require(ok):
    if not ok:
        raise Error()


def reject_constant(_):
    raise Error()


def decode(raw):
    try:
        return json.loads(raw.decode("utf-8"), parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise Error() from None


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode("ascii")


def fields(obj, names, optional=""):
    require(isinstance(obj, dict))
    required = set(names.split())
    require(required <= obj.keys() <= required.union(optional.split()))


def integer(value, low=0, high=None):
    require(type(value) is int and low <= value and (high is None or value <= high))


def array(value):
    require(isinstance(value, list))
    return value


def string(value):
    require(isinstance(value, str) and value)
    return value


def identifier(value):
    require(re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", string(value)))
    return value


def package(value):
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", string(value)))


@lru_cache(maxsize=32768)
def version_key(value):
    return tuple(map(int, value.split(".")))


def version(value):
    require(re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", string(value)))
    return version_key(value)


def deployment_fields(obj):
    if "criticality" in obj:
        integer(obj["criticality"], 1, 5)
    if "windows" in obj:
        windows = array(obj["windows"])
        for day in windows:
            integer(day, 0, 6)
        require(windows and len(set(windows)) == len(windows))


def reset(obj):
    fields(obj, "teams deployments feed_token scanner_token ops_token")
    tokens = [string(obj[role + "_token"]) for role in ("feed", "scanner", "ops")]
    teams = set()
    for team in array(obj["teams"]):
        fields(team, "team_id token")
        tid = identifier(team["team_id"])
        require(tid not in teams)
        teams.add(tid)
        tokens.append(string(team["token"]))
    require(len(tokens) == len(set(tokens)))
    deployments = set()
    for dep in array(obj["deployments"]):
        fields(dep, "deployment_id team_id criticality windows")
        did = identifier(dep["deployment_id"])
        require(did not in deployments and identifier(dep["team_id"]) in teams)
        deployments.add(did)
        deployment_fields(dep)


def validate(action, body):
    require(isinstance(body, dict))
    integer(body.get("day"))
    if action == "tokens":
        if "role" in body:
            fields(body, "role token day")
            require(body["role"] in ("feed", "scanner"))
        else:
            fields(body, "team_id token day")
            identifier(body["team_id"])
        string(body["token"])
    elif action == "releases":
        fields(body, "package version day")
        package(body["package"])
        version(body["version"])
    elif action == "advisories":
        fields(body, "advisory_id package ranges severity likelihood day")
        identifier(body["advisory_id"])
        package(body["package"])
        integer(body["severity"], 0, 100)
        integer(body["likelihood"], 0, 1000)
        require(1 <= len(array(body["ranges"])) <= 10)
        for span in body["ranges"]:
            fields(span, "introduced fixed")
            start, end = (version(v) if v is not None else None
                          for v in (span["introduced"], span["fixed"]))
            require(start is None or end is None or start < end)
    elif action == "exploited":
        fields(body, "day")
    elif action == "scans":
        fields(body, "day packages")
        seen = set()
        for item in array(body["packages"]):
            fields(item, "package version")
            package(item["package"])
            version(item["version"])
            require(item["package"] not in seen)
            seen.add(item["package"])
    elif action == "changes":
        fields(body, "day", "criticality windows")
        require(len(body) > 1)
        deployment_fields(body)
    elif action == "plans":
        fields(body, "day slots")
        integer(body["slots"], 0, 1000)
    else:
        raise Error(404, "not_found")
