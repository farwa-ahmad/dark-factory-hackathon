"""Current fleet, reconstructed entirely from completed operations."""
from bisect import bisect_right, insort
from collections import defaultdict
import re

from planner import choose_upgrades
from validation import Error, identifier, require, version_key


def conflict(condition, code):
    if condition:
        raise Error(409, code)


def found(ok):
    if not ok:
        raise Error(404, "not_found")


def contains(advisory, version):
    v = version_key(version)
    return any((r["introduced"] is None or version_key(r["introduced"]) <= v)
               and (r["fixed"] is None or v < version_key(r["fixed"]))
               for r in advisory["ranges"])


class Fleet:
    def __init__(self, config):
        self.day = 0
        self.tokens = {}
        self.callers = {}
        self.retired = set()
        self.deployments = {}
        self.releases = {}
        self.released = set()
        self.advisories = {}
        self.by_package = defaultdict(list)
        self.affected = {}
        self.exposures = {}
        self.open_ids = defaultdict(list)
        self.planned = set()
        self.completed = {}
        # Per deadline, keep counts and risk before the overdue multiplier.
        # Time can jump without a scan or a pass over every open exposure.
        self.due = defaultdict(lambda: [0, 0, 0])
        if config is None:
            return
        for role in ("feed", "ops", "scanner"):
            self.rotate(role, config[role + "_token"])
        for team in config["teams"]:
            self.rotate("team/" + team["team_id"], team["token"])
        for d in config["deployments"]:
            self.deployments[d["deployment_id"]] = dict(d, packages={}, last_scan_day=None)

    def rotate(self, caller, token):
        if caller in self.tokens:
            old = self.tokens[caller]
            self.retired.add(old)
            del self.callers[old]
        self.tokens[caller] = token
        self.callers[token] = caller

    def visible(self, caller, did):
        dep = self.deployments.get(did)
        return dep is not None and (not caller.startswith("team/") or caller[5:] == dep["team_id"])

    def check_path(self, caller, action, target):
        if action in ("scans", "changes", "deployment"):
            found(self.visible(caller, target))
        if action in ("exploited", "advisory"):
            found(target in self.advisories)

    def deployment(self, did, changes=None):
        d = self.deployments[did]
        packages = [{"package": p, "version": v} for p, v in d["packages"].items()]
        return {"deployment": {**d, "packages": packages, **(changes or {})}}

    def decide(self, action, target, body):
        """Construct the result without mutating state. Only apply after commit."""
        day = body["day"]
        conflict(day < self.day, "stale_time")
        if action == "tokens":
            if "team_id" in body:
                found("team/" + body["team_id"] in self.tokens)
            token = body["token"]
            conflict(token in self.callers or token in self.retired, "token_taken")
            return 200, {"token": {k: v for k, v in body.items() if k != "token"}}
        if action == "releases":
            conflict((body["package"], body["version"]) in self.released, "already_released")
            return 201, {"release": body}
        if action == "advisories":
            conflict(body["advisory_id"] in self.advisories, "already_exists")
            entry = dict(body, published_day=day, exploited_day=None)
            del entry["day"]
            return 201, {"advisory": entry}
        if action == "exploited":
            entry = self.advisories[target]
            conflict(entry["exploited_day"] is not None, "already_exploited")
            return 200, {"advisory": dict(entry, exploited_day=day)}
        if action == "scans":
            for item in body["packages"]:
                conflict((item["package"], item["version"]) not in self.released, "unknown_release")
            packages = sorted(body["packages"], key=lambda p: p["package"])
            return 200, {"deployment": {**self.deployments[target], "packages": packages,
                                        "last_scan_day": day}}
        if action == "changes":
            return 200, self.deployment(target, {k: v for k, v in body.items() if k != "day"})
        if action == "plans":
            conflict(day in self.planned, "already_planned")
            moves = choose_upgrades(day, body["slots"], self.deployments, self.releases,
                                    self.advisories, self.exposures)
            upgrades = [{"deployment_id": did, "package": p, "version": v} for did, p, v in moves]
            return 201, {"plan": dict(body, upgrades=upgrades)}
        raise Error(404, "not_found")

    def open(self, did, aid):
        severity = self.advisories[aid]["severity"]
        delay = 7 if severity >= 90 else 30 if severity >= 70 else 90 if severity >= 40 else 180
        self.exposures[did, aid] = {"opened_day": self.day, "fix_by": self.day + delay}
        insort(self.open_ids[did], aid)
        self.account(did, aid, 1)

    def account(self, did, aid, sign):
        deadline = self.exposures[did, aid]["fix_by"]
        adv = self.advisories[aid]
        active = adv["exploited_day"] is not None
        weight = self.deployments[did]["criticality"] * adv["severity"] * (10 if active else 1)
        totals = self.due[deadline]
        totals[0] += sign
        totals[1] += sign * active
        totals[2] += sign * weight
        if not totals[0]:
            del self.due[deadline]

    def matches(self, package, version):
        if version is None:
            return frozenset()
        key = package, version
        if key not in self.affected:
            self.affected[key] = frozenset(aid for aid in self.by_package[package]
                                           if contains(self.advisories[aid], version))
        return self.affected[key]

    def update_deployment(self, record):
        did = record["deployment_id"]
        old = self.deployments[did]["packages"]
        new = {p["package"]: p["version"] for p in record["packages"]}
        reprice = record["criticality"] != self.deployments[did]["criticality"]
        if reprice:
            for aid in self.open_ids[did]:
                self.account(did, aid, -1)
        self.deployments[did] = dict(record, packages=new)
        if reprice:
            for aid in self.open_ids[did]:
                self.account(did, aid, 1)
        for package in old.keys() | new.keys():
            if old.get(package) == new.get(package):
                continue
            before = self.matches(package, old.get(package))
            after = self.matches(package, new.get(package))
            for aid in before - after:
                self.account(did, aid, -1)
                del self.exposures[did, aid]
                self.open_ids[did].remove(aid)
            for aid in after - before:
                self.open(did, aid)

    def apply(self, day, reply, new_token):
        self.day = day
        if "token" in reply:
            record = reply["token"]
            caller = record["role"] if "role" in record else "team/" + record["team_id"]
            self.rotate(caller, new_token)
        elif "release" in reply:
            record = reply["release"]
            pkg, ver = record["package"], record["version"]
            self.released.add((pkg, ver))
            insort(self.releases.setdefault(pkg, []), ver, key=version_key)
        elif "advisory" in reply:
            record = reply["advisory"]
            aid, pkg = record["advisory_id"], record["package"]
            if record["exploited_day"] is not None:
                affected = [did for did in self.deployments if (did, aid) in self.exposures]
                for did in affected:
                    self.account(did, aid, -1)
                self.advisories[aid] = record
                for did in affected:
                    self.account(did, aid, 1)
                return
            self.advisories[aid] = record
            self.by_package[pkg].append(aid)
            self.affected.clear()
            for did, dep in self.deployments.items():
                if pkg in dep["packages"] and contains(record, dep["packages"][pkg]):
                    self.open(did, aid)
        elif "deployment" in reply:
            self.update_deployment(reply["deployment"])
        elif "plan" in reply:
            self.planned.add(day)

    def page(self, caller, params):
        selected = params.get("deployment_id")
        if selected is not None:
            found(self.visible(caller, selected))
        limit = params.get("limit", "100")
        require(re.fullmatch(r"[0-9]+", limit) and len(limit.lstrip("0")) <= 3)
        limit = int(limit.lstrip("0") or "0")
        require(1 <= limit <= 500)
        start, cursor = "", ""
        if "after" in params:
            parts = params["after"].split("/")
            require(len(parts) == 2)
            start, cursor = map(identifier, parts)
        rows = []
        for did in [selected] if selected is not None else sorted(self.deployments):
            if did < start or not self.visible(caller, did):
                continue
            ids = self.open_ids.get(did, [])
            offset = bisect_right(ids, cursor) if did == start else 0
            for aid in ids[offset:]:
                if len(rows) == limit:
                    return {"exposures": rows, "has_more": True}
                exposure = self.exposures[did, aid]
                adv = self.advisories[aid]
                pkg = adv["package"]
                rows.append({**exposure, "deployment_id": did, "advisory_id": aid,
                             "package": pkg, "version": self.deployments[did]["packages"][pkg],
                             "exploited": adv["exploited_day"] is not None,
                             "overdue": self.day > exposure["fix_by"]})
        return {"exposures": rows, "has_more": False}

    def summary(self):
        overdue = exploited = risk = 0
        for deadline, (count, active, weight) in self.due.items():
            late = self.day > deadline
            if late:
                overdue += count
            exploited += active
            risk += weight * (5 if late else 1)
        return {"day": self.day, "open_exposures": len(self.exposures),
                "overdue": overdue, "exploited_open": exploited, "risk": risk}
