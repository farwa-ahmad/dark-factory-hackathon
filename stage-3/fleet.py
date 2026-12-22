"""Current fleet, reconstructed entirely from completed operations."""
from bisect import bisect_right, insort
from collections import defaultdict
import re
from typing import NamedTuple

from planner import choose_upgrades
from validation import Error, identifier, package_key, require
from versions import ECOSYSTEMS, order


def conflict(condition, code):
    if condition:
        raise Error(409, code)


def found(ok):
    if not ok:
        raise Error(404, "not_found")


def contains(advisory, version):
    eco = advisory["ecosystem"]
    v = order(eco, version)
    return any((r["introduced"] is None or order(eco, r["introduced"]) <= v)
               and (r["fixed"] is None or v < order(eco, r["fixed"]))
               for r in advisory["ranges"])


def release_key(record):
    key = package_key(record)
    return key, order(key[0], record["version"])


def package_record(key, version):
    return {"ecosystem": key[0], "package": key[1], "version": version}


class Snapshot(NamedTuple):
    day: int
    deployments: dict
    openings: dict | None
    due: dict


class Fleet:
    def __init__(self, config):
        self.day = 0
        self.history_floor = 0
        self.past = []
        self.changed = set()
        self.open_dates = {}
        self.requires = {}
        self.via_cache = {}
        self.tokens = {}
        self.callers = {}
        self.retired = set()
        self.deployments = {}
        self.releases = {}
        self.released = {}
        self.yanked = set()
        self.freezes = defaultdict(list)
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

    def advance(self, day):
        """Freeze the previous day. Share immutable records across unchanged days."""
        if day == self.day:
            return
        openings = self.past[-1].openings.copy() if self.past else {}
        for did in self.changed:
            ids = tuple(self.open_ids[did])
            openings[did] = ids, tuple(self.exposures[did, aid] for aid in ids)
        self.changed.clear()
        totals = {due: tuple(counts) for due, counts in self.due.items()}
        self.past.append(Snapshot(self.day, self.deployments.copy(), openings, totals))
        self.day = day

    def as_of(self, params):
        day = self.day
        if "as_of" in params:
            text = params["as_of"]
            require(re.fullmatch(r"[0-9]+", text))
            digits = text.lstrip("0") or "0"
            require(len(digits) <= len(str(self.day)))
            day = int(digits)
            require(self.history_floor <= day <= self.day)
        if day == self.day:
            return Snapshot(day, self.deployments, None, self.due)
        index = bisect_right(self.past, day, key=lambda view: view.day) - 1
        # On quiet days, holdings stay fixed while overdue status may change.
        return self.past[index]._replace(day=day)

    def via(self, packages):
        """Reachability follows declared edges, including currently broken bounds."""
        key = tuple(packages.items())
        if key in self.via_cache:
            return self.via_cache[key]
        edges = {}
        roots = set(packages)
        for pkg, version in packages.items():
            deps = self.requires.get((pkg, order(pkg[0], version)), ())
            edges[pkg] = [target for target, _ in deps if target in packages]
            roots.difference_update(edges[pkg])
        paths = {pkg: [] for pkg in packages}
        for root in sorted(roots):
            pending, seen = [root], set()
            while pending:
                pkg = pending.pop()
                if pkg not in seen:
                    seen.add(pkg)
                    paths[pkg].append(root[1])
                    pending.extend(edges[pkg])
        if len(self.via_cache) >= 2048:
            self.via_cache.clear()
        self.via_cache[key] = paths
        return paths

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

    def deployment(self, did, changes=None, snapshot=None):
        d = (snapshot.deployments if snapshot else self.deployments)[did]
        packages = [package_record(p, v) for p, v in d["packages"].items()]
        return {"deployment": {**d, "packages": packages, **(changes or {})}}

    def decide(self, caller, action, target, body):
        """Construct the result without mutating state. Only apply after commit."""
        day = body["day"]
        conflict(day < self.day, "stale_time")
        if action == "tokens":
            if "team_id" in body:
                found("team/" + body["team_id"] in self.tokens)
            token = body["token"]
            conflict(token in self.callers or token in self.retired, "token_taken")
            return 200, {"token": {k: v for k, v in body.items() if k != "token"}}
        if action == "freezes":
            found(self.visible(caller, body["deployment_id"]))
            return 201, {"freeze": body}
        if action in ("releases", "yanks"):
            key = release_key(body)
            released = self.released.get(key)
            if action == "releases":
                conflict(released is not None, "already_released")
                return 201, {"release": dict(body, ecosystem=key[0][0],
                                             requires=body.get("requires", []))}
            conflict(released is None, "unknown_release")
            conflict((key[0], released) in self.yanked, "already_yanked")
            return 200, {"yank": dict(package_record(key[0], released), day=day)}
        if action == "advisories":
            conflict(body["advisory_id"] in self.advisories, "already_exists")
            entry = dict(body, ecosystem=package_key(body)[0], published_day=day, exploited_day=None)
            del entry["day"]
            return 201, {"advisory": entry}
        if action == "exploited":
            entry = self.advisories[target]
            conflict(entry["exploited_day"] is not None, "already_exploited")
            return 200, {"advisory": dict(entry, exploited_day=day)}
        if action == "scans":
            for item in body["packages"]:
                conflict(release_key(item) not in self.released, "unknown_release")
            packages = [package_record(package_key(p), p["version"])
                        for p in sorted(body["packages"], key=package_key)]
            return 200, {"deployment": {**self.deployments[target], "packages": packages,
                                        "last_scan_day": day}}
        if action == "changes":
            return 200, self.deployment(target, {k: v for k, v in body.items() if k != "day"})
        if action == "plans":
            conflict(day in self.planned, "already_planned")
            moves = choose_upgrades(day, body["slots"], self.deployments, self.releases,
                                    self.advisories, self.exposures, self.yanked, self.freezes,
                                    self.requires)
            upgrades = [dict(package_record(p, v), deployment_id=did) for did, p, v in moves]
            return 201, {"plan": dict(body, upgrades=upgrades)}
        raise Error(404, "not_found")

    def open(self, did, aid):
        severity = self.advisories[aid]["severity"]
        delay = 7 if severity >= 90 else 30 if severity >= 70 else 90 if severity >= 40 else 180
        self.exposures[did, aid] = self.open_dates.setdefault(
            (self.day, delay), {"opened_day": self.day, "fix_by": self.day + delay})
        self.changed.add(did)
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
        key = package, order(package[0], version)
        if key not in self.affected:
            self.affected[key] = frozenset(aid for aid in self.by_package[package]
                                           if contains(self.advisories[aid], version))
        return self.affected[key]

    def update_deployment(self, record):
        did = record["deployment_id"]
        old = self.deployments[did]["packages"]
        new = {package_key(p): p["version"] for p in record["packages"]}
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
                self.changed.add(did)
                self.account(did, aid, -1)
                del self.exposures[did, aid]
                self.open_ids[did].remove(aid)
            for aid in after - before:
                self.open(did, aid)

    def apply(self, day, reply, new_token):
        self.advance(day)
        if "token" in reply:
            record = reply["token"]
            caller = record["role"] if "role" in record else "team/" + record["team_id"]
            self.rotate(caller, new_token)
        elif "freeze" in reply:
            record = reply["freeze"]
            self.freezes[record["deployment_id"]].append((record["from"], record["until"]))
        elif "yank" in reply:
            record = reply["yank"]
            self.yanked.add((package_key(record), record["version"]))
        elif "release" in reply:
            record = reply["release"]
            pkg, ver = package_key(record), record["version"]
            key = release_key(record)
            self.released[key] = ver
            self.requires[key] = [((pkg[0], dep["package"]), dep["range"])
                                  for dep in record.get("requires", ())]
            insort(self.releases.setdefault(pkg, []), ver, key=lambda v: order(pkg[0], v))
        elif "advisory" in reply:
            # Migrate the live copy only. The journal keeps the original answer.
            record = {"ecosystem": "plain", **reply["advisory"]}
            aid, pkg = record["advisory_id"], package_key(record)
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
        eco = params.get("ecosystem")
        require(eco is None or eco in ECOSYSTEMS)
        limit = params.get("limit", "100")
        require(re.fullmatch(r"[0-9]+", limit) and len(limit.lstrip("0")) <= 3)
        limit = int(limit.lstrip("0") or "0")
        require(1 <= limit <= 500)
        start, cursor = "", ""
        if "after" in params:
            parts = params["after"].split("/")
            require(len(parts) == 2)
            start, cursor = map(identifier, parts)
        view = self.as_of(params)
        rows = []
        for did in [selected] if selected is not None else sorted(self.deployments):
            if did < start or not self.visible(caller, did):
                continue
            if view.openings is None:
                ids, entries = self.open_ids.get(did, ()), None
            else:
                ids, entries = view.openings.get(did, ((), ()))
            offset = bisect_right(ids, cursor) if did == start else 0
            packages = view.deployments[did]["packages"]
            paths = None
            for i in range(offset, len(ids)):
                aid = ids[i]
                adv = self.advisories[aid]
                if eco is not None and eco != adv["ecosystem"]:
                    continue
                if len(rows) == limit:
                    return {"exposures": rows, "has_more": True}
                exposure = self.exposures[did, aid] if entries is None else entries[i]
                pkg = package_key(adv)
                if paths is None:
                    paths = self.via(packages)
                flagged = adv["exploited_day"]
                rows.append({**exposure, "deployment_id": did, "advisory_id": aid,
                             **package_record(pkg, packages[pkg]), "via": paths[pkg],
                             "exploited": flagged is not None and flagged <= view.day,
                             "overdue": view.day > exposure["fix_by"]})
        return {"exposures": rows, "has_more": False}

    def summary(self, view):
        total = overdue = exploited = risk = 0
        for deadline, (count, active, weight) in view.due.items():
            total += count
            late = view.day > deadline
            if late:
                overdue += count
            exploited += active
            risk += weight * (5 if late else 1)
        return {"day": view.day, "open_exposures": total,
                "overdue": overdue, "exploited_open": exploited, "risk": risk}
