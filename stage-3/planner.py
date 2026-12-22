"""Rank patch opportunities by the cost of waiting for another window."""

from bisect import bisect_left
from collections import defaultdict

from versions import order


def _catalogue(eco, versions, notices, day):
    """Sweep range boundaries once per package, including overlapping ranges.

    Each bit represents one advisory. The mask distinguishes zero-weight
    closures and disjoint affected intervals even when totals coincide.
    """
    keys = [order(eco, v) for v in versions]
    events = defaultdict(list)
    weights = {}
    for index, (aid, adv) in enumerate(notices):
        bit = 1 << index
        flagged = adv["exploited_day"]
        # Integer relative prices. Discount likelihood as unflagged notices age.
        age = day - adv["published_day"]
        factor = (10000 if flagged is not None and flagged <= day
                  else 1000 + 3 * adv["likelihood"] * 10 // (10 + age))
        price = adv["severity"] * factor
        weights[aid] = bit, price
        for interval in adv["ranges"]:
            low, high = interval["introduced"], interval["fixed"]
            start = bisect_left(keys, order(eco, low)) if low else 0
            end = bisect_left(keys, order(eco, high)) if high else len(keys)
            if start < end:
                events[start].append((bit, price, 1))
                events[end].append((bit, price, -1))

    active = defaultdict(int)
    states = []
    mask = total = 0
    for i in range(len(keys)):
        for bit, price, delta in events.get(i, ()):
            active[bit] += delta
            if active[bit] == 0:
                mask ^= bit
                total -= price
            elif active[bit] == 1 and delta == 1:
                mask |= bit
                total += price
        states.append((total, mask))
    return states, weights


def _wait(day, windows, freezes):
    # Jump past entire freezes, even overlapping ones of unbounded duration.
    if day % 7 not in windows:
        return 0
    start = day + 1
    for first, last in sorted(freezes):
        if first <= day <= last:
            return 0
        candidate = start + min((w - start) % 7 for w in windows)
        if candidate < first:
            return candidate - day
        if candidate <= last:
            start = last + 1
    return start - day + min((w - start) % 7 for w in windows)


class Plan:
    """Search only packages forced to move by a broken requirement."""

    def __init__(self, slots, releases, yanked, requires):
        self.left = slots
        self.opened = set()
        self.selected = defaultdict(dict)
        self.keys = {p: [order(p[0], v) for v in vs] for p, vs in releases.items()}
        self.available = {p: [i for i, v in enumerate(vs) if (p, v) not in yanked]
                          for p, vs in releases.items()}
        self.edges = {}
        for p, keys in self.keys.items():
            for i, k in enumerate(keys):
                edges = {}
                for q, bounds in requires.get((p, k), ()):
                    values = self.keys.get(q, ())
                    low, high = bounds["introduced"], bounds["fixed"]
                    edges[q] = (bisect_left(values, order(q[0], low)) if low else 0,
                                bisect_left(values, order(q[0], high)) if high else len(values))
                self.edges[p, i] = edges
        self.running = {}
        self.incoming = {}

    def register(self, did, packages):
        running = self.running[did] = {}
        incoming = self.incoming[did] = defaultdict(list)
        for p, v in packages.items():
            i = running[p] = bisect_left(self.keys[p], order(p[0], v))
            for q, bounds in self.edges[p, i].items():
                incoming[q].append((p, bounds))

    def find(self, did, root, targets, limit):
        running = self.running[did]
        fixed = self.selected[did]
        if root in fixed:
            return None
        extra = {}
        incoming = self.incoming[did]

        def domain(q):
            # A new release must satisfy both directions of every edge
            # between it and the versions already committed in this branch.
            low, high = running[q] + 1, len(self.keys[q])
            for moved in (fixed, extra):
                for other, j in moved.items():
                    bounds = self.edges[other, j].get(q)
                    if bounds:
                        low, high = max(low, bounds[0]), min(high, bounds[1])
            for j in reversed(self.available[q]):
                if j < low:
                    break
                if j >= high:
                    continue
                for r, (a, b) in self.edges[q, j].items():
                    if r not in running:
                        break
                    v = extra.get(r, fixed.get(r))
                    if v is not None and not a <= v < b:
                        break
                else:
                    yield j

        def search(p, options, budget, pending):
            if len(extra) >= limit:
                return None
            for i in options:
                cost = int(p[0] == "plain" or (p, i) not in self.opened)
                if cost > budget:
                    continue
                # All already chosen releases are immutable in this branch.
                # A violated edge touching one forces its other endpoint.
                extra[p] = i
                todo = pending.copy()
                valid = True
                for q, (low, high) in self.edges[p, i].items():
                    if q not in running:
                        valid = False
                        break
                    j = extra.get(q, fixed.get(q, running[q]))
                    if not low <= j < high:
                        if q in extra or q in fixed or j >= high:
                            valid = False
                            break
                        todo[q] = None
                if valid:
                    for q, (low, high) in incoming.get(p, ()):
                        if q not in fixed and q not in extra and not low <= i < high:
                            todo[q] = None
                    # Changed clients may impose different bounds from the scan.
                    for moved in (fixed, extra):
                        for q, j in moved.items():
                            bound = self.edges[q, j].get(p)
                            if bound and not bound[0] <= i < bound[1]:
                                valid = False
                                break
                if valid:
                    if not todo:
                        return extra.copy()
                    remaining = budget - cost
                    if len(todo) + len(extra) <= limit:
                        # Each forced package needs a distinct slot unless
                        # another deployment already paid for a usable target.
                        minimum = 0
                        smallest = None
                        for q in todo:
                            choices = list(domain(q))
                            if not choices:
                                break
                            if q[0] == "plain" or not any((q, j) in self.opened for j in choices):
                                minimum += 1
                            if minimum > remaining:
                                break
                            if smallest is None or len(choices) < len(smallest):
                                next_package, smallest = q, choices
                        else:
                            del todo[next_package]
                            found = search(next_package, smallest, remaining, todo)
                            if found:
                                return found
                del extra[p]
            return None

        return search(root, targets, self.left, {})

    def add(self, did, moves):
        for p, i in moves.items():
            if p[0] == "plain" or (p, i) not in self.opened:
                self.left -= 1
                self.opened.add((p, i))
            self.selected[did][p] = i

    def result(self, releases):
        return [(d, p, releases[p][i]) for d, moves in self.selected.items()
                for p, i in moves.items()]


def choose_upgrades(day, slots, deployments, releases, advisories, exposures,
                    yanked, freezes, requires):
    """Rank slots by combined benefit to their eligible deployments."""
    if not slots:
        return []
    notices = defaultdict(list)
    for aid, adv in advisories.items():
        notices[adv["ecosystem"], adv["package"]].append((aid, adv))

    plan = Plan(slots, releases, yanked, requires)
    eligible = defaultdict(list)
    for did, dep in deployments.items():
        wait = _wait(day, dep["windows"], freezes.get(did, ()))
        if wait:
            plan.register(did, dep["packages"])
            for package, version in dep["packages"].items():
                eligible[package].append((did, version, wait, dep["criticality"]))

    groups = defaultdict(list)
    benefits = defaultdict(int)
    required = set()
    for package, rows in eligible.items():
        eco, _ = package
        versions = releases[package]
        available = plan.available[package]
        if not available:
            continue
        latest = available[-1]
        states, weights = _catalogue(eco, versions, notices[package], day)
        targets = sorted((states[i][0], -i, states[i][1]) for i in available)
        choices = {}
        for did, version, wait, criticality in rows:
            pos = plan.running[did][package]
            if pos >= latest:
                continue
            current, mask = states[pos]
            if mask:
                # Prefer newest on ties. Count new exposures against the gain.
                if pos not in choices:
                    choices[pos] = [-t[1] for t in targets
                                    if -t[1] > pos and mask & ~t[2]]
                options = choices[pos]
                if not options:
                    continue
                bundle = plan.find(did, package, options, len(plan.running[did]))
                if not bundle:
                    continue
                index = bundle[package]
                residual, remaining = states[index]
                gain = (current - residual) * (wait + 2)
                closed = mask & ~remaining
                for aid, (bit, price) in weights.items():
                    if closed & bit:
                        due = exposures[did, aid]["fix_by"]
                        late_days = max(0, day + wait - max(day, due + 1))
                        gain += 4 * late_days * price
                gain //= len(bundle)
            elif not states[latest][1]:
                # Safe preventive upgrades can join an existing group for free.
                index = latest
                options = [index]
                gain = 1
            else:
                continue

            group = (package, index, did if eco == "plain" else "")
            groups[group].append((did, options))
            benefits[group] += criticality * gain
            if mask:
                required.add(group)

    # Even zero-weight closures take precedence over purely preventive slots.
    ranked = sorted(groups, key=lambda g: (g not in required, -benefits[g], g))
    # Recheck against all choices already fixed on this deployment. A failed
    # search stays impossible: any later extension could have been added here
    # as one set, and paying for other groups never increases capacity.
    for group in ranked:
        package = group[0]
        if not plan.left and package[0] == "plain":
            continue
        for did, options in sorted(groups[group]):
            limit = len(plan.running[did]) if group in required else 1
            moves = plan.find(did, package, options, limit)
            if moves:
                plan.add(did, moves)
    return plan.result(releases)
