"""Wire types and request validation. No access to mutable fleet state."""
import json
import re
from versions import ECOSYSTEMS, order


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


def package_key(record):
    return record.get("ecosystem", "plain"), record["package"]


def version(ecosystem, value):
    try:
        return order(ecosystem, string(value))
    except ValueError:
        raise Error() from None


def validate_package(entry):
    package(entry["package"])
    ecosystem, name = package_key(entry)
    require(ecosystem in ECOSYSTEMS)
    if "version" in entry:
        version(ecosystem, entry["version"])
    return ecosystem, name


def validate_range(ecosystem, span):
    fields(span, "introduced fixed")
    start, end = (version(ecosystem, v) if v is not None else None
                  for v in (span["introduced"], span["fixed"]))
    require(start is None or end is None or start < end)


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
    elif action in ("releases", "yanks"):
        optional = "ecosystem requires" if action == "releases" else "ecosystem"
        fields(body, "package version day", optional)
        ecosystem, name = validate_package(body)
        deps = array(body.get("requires", []))
        require(len(deps) <= 10)
        seen = {name}
        for dep in deps:
            fields(dep, "package range")
            package(dep["package"])
            require(dep["package"] not in seen)
            seen.add(dep["package"])
            validate_range(ecosystem, dep["range"])
    elif action == "freezes":
        fields(body, "deployment_id from until day")
        identifier(body["deployment_id"])
        integer(body["from"], body["day"])
        integer(body["until"], body["from"])
    elif action == "advisories":
        fields(body, "advisory_id package ranges severity likelihood day", "ecosystem")
        identifier(body["advisory_id"])
        ecosystem, _ = validate_package(body)
        integer(body["severity"], 0, 100)
        integer(body["likelihood"], 0, 1000)
        require(1 <= len(array(body["ranges"])) <= 10)
        for span in body["ranges"]:
            validate_range(ecosystem, span)
    elif action == "exploited":
        fields(body, "day")
    elif action == "scans":
        fields(body, "day packages")
        seen = set()
        for item in array(body["packages"]):
            fields(item, "package version", "ecosystem")
            key = validate_package(item)
            require(key not in seen)
            seen.add(key)
    elif action == "changes":
        fields(body, "day", "criticality windows")
        require(len(body) > 1)
        deployment_fields(body)
    elif action == "plans":
        fields(body, "day slots")
        integer(body["slots"], 0, 1000)
    else:
        raise Error(404, "not_found")
