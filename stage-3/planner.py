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
        self.domains = {}
        self.free = defaultdict(int)
        self.allowed = {p: sum(1 << i for i in indices)
                        for p, indices in self.available.items()}
        self.links = defaultdict(dict)
        self.missing = defaultdict(dict)
        # Build compatibility tables once for the fleet. Each row maps one
        # source version to all permitted partner versions, in both directions.
        changes = defaultdict(lambda: defaultdict(int))
        for (p, i), edges in self.edges.items():
            for q, (lo, hi) in edges.items():
                self.missing[p][q] = self.missing[p].get(q, 0) | (1 << i)
                if q not in self.keys:
                    continue
                if q not in self.links[p]:
                    for a, b in ((p, q), (q, p)):
                        self.links[a][b] = [(1 << len(self.keys[b])) - 1] * len(self.keys[a])
                self.links[p][q][i] &= (1 << hi) - (1 << lo)
                # Reverse constraints exclude i outside [lo, hi).
                delta = changes[q, p]
                delta[0] ^= 1 << i
                delta[lo] ^= 1 << i
                delta[hi] ^= 1 << i
        for (p, q), delta in changes.items():
            excluded = 0
            rows = self.links[p][q]
            for i in range(len(rows)):
                excluded ^= delta.get(i, 0)
                rows[i] &= ~excluded

    def register(self, did, packages):
        running = self.running[did] = {}
        domains = self.domains[did] = {}
        for p, v in packages.items():
            i = running[p] = bisect_left(self.keys[p], order(p[0], v))
            newer = self.allowed[p] & (-2 << i)
            for q, mask in self.missing[p].items():
                if q not in packages:
                    newer &= ~mask
            domains[p] = newer | (1 << i)

    def find(self, did, root, targets, limit):
        running = self.running[did]
        fixed = self.selected[did]
        if root in fixed or not targets or not limit:
            return None
        if not self.left and not self.free[root]:
            return None
        # Fast path for single-upgrade walks, including preventive changes.
        if limit == 1:
            for i in targets:
                if not self.left and not self.free[root] & (1 << i):
                    continue
                if not self.domains[did][root] & (1 << i):
                    continue
                if all(rows[i] & (1 << fixed.get(q, running[q]))
                       for q, rows in self.links[root].items() if q in running):
                    return {root: i}
            return None

        # Other connected components can keep their current valid plan.
        domains = {root: self.domains[did][root] & sum(1 << i for i in targets)}
        if not domains[root]:
            return None
        stack = [root]
        while stack:
            p = stack.pop()
            for q in self.links[p]:
                if q in running and q not in domains:
                    domains[q] = 1 << fixed[q] if q in fixed else self.domains[did][q]
                    stack.append(q)
        stay = {p: 1 << running[p] for p in domains}
        free = {p: self.free[p] | stay[p] for p in domains}

        def solve(values, queue):
            # Arc consistency. Two unchanged endpoints can keep a broken
            # requirement, but any changed endpoint must satisfy both sides.
            while True:
                while queue:
                    p = queue.pop()
                    mask = values[p]
                    for q, rows in self.links[p].items():
                        if q not in values:
                            continue
                        other = values[q]
                        support = stay[q] if mask & stay[p] else 0
                        bits = mask
                        while bits and support & other != other:
                            i = bits.bit_length() - 1
                            support |= rows[i]
                            bits ^= 1 << i
                        reduced = other & support
                        if not reduced:
                            return None
                        if reduced != other:
                            values[q] = reduced
                            queue.append(q)

                forced = [p for p, m in values.items() if p not in fixed and not m & stay[p]]
                paid = sum(not values[p] & free[p] for p in forced)
                if paid > self.left or len(forced) > limit:
                    return None
                # At capacity every nonmandatory choice must be free.
                if paid == self.left or len(forced) == limit:
                    for p, m in values.items():
                        if p in fixed:
                            continue
                        if len(forced) == limit and m & stay[p]:
                            reduced = stay[p]
                        elif paid == self.left and m & free[p]:
                            reduced = m & free[p]
                        else:
                            continue
                        if reduced != m:
                            values[p] = reduced
                            queue.append(p)
                if not queue:
                    break

            # Once every forced choice is unique, all optional packages can
            # stay: propagation checked them against every fixed endpoint.
            pending = [p for p in forced if values[p].bit_count() > 1]
            if not pending:
                return {p: values[p].bit_length() - 1 for p in forced}
            p = root if root in pending else min(pending, key=lambda q: values[q].bit_count())
            bits = values[p]
            options = targets if p == root else range(bits.bit_length() - 1, -1, -1)
            for i in options:
                if bits & (1 << i):
                    child = values.copy()
                    child[p] = 1 << i
                    result = solve(child, [p])
                    if result:
                        return result
            return None

        return solve(domains, list(domains))

    def add(self, did, moves):
        for p, i in moves.items():
            if p[0] == "plain" or (p, i) not in self.opened:
                self.left -= 1
                self.opened.add((p, i))
                if p[0] != "plain":
                    self.free[p] |= 1 << i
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
