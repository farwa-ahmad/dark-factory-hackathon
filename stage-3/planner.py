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


class _NeedPropagation(Exception):
    """Switch from local constraint checks to the full solver."""


class Plan:
    """Try local repairs first, then propagate constraints for hard cases."""

    LOCAL_TRIALS = 64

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
        self.base = {}
        self.incoming = {}
        self.near = {}
        self.memo = defaultdict(dict)
        self.domains = {}
        self.free = defaultdict(int)
        self.allowed = {p: sum(1 << i for i in indices)
                        for p, indices in self.available.items()}
        self.links = None
        self.requires_mask = defaultdict(dict)
        self.client_masks = {}
        for (p, i), edges in self.edges.items():
            for q in edges:
                self.requires_mask[p][q] = self.requires_mask[p].get(q, 0) | (1 << i)

    def _build_links(self):
        self.links = defaultdict(dict)
        # Build compatibility tables once for the fleet. Each row maps one
        # source version to all permitted partner versions, in both directions.
        changes = defaultdict(lambda: defaultdict(int))
        for (p, i), edges in self.edges.items():
            for q, (lo, hi) in edges.items():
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
        self.domains[did] = {}
        incoming = self.incoming[did] = defaultdict(list)
        for p, v in packages.items():
            i = running[p] = bisect_left(self.keys[p], order(p[0], v))
            for q, bounds in self.edges[p, i].items():
                incoming[q].append((p, bounds))

    def _newer(self, did, p):
        """Mask of unyanked upgrades whose prerequisites are all installed."""
        cache = self.domains[did]
        if p not in cache:
            running = self.running[did]
            mask = self.allowed[p] & (-2 << running[p])
            for q, invalid in self.requires_mask[p].items():
                if q not in running:
                    mask &= ~invalid
            cache[p] = mask
        return cache[p]

    def _clients(self, client, dependency, index):
        """Client releases that tolerate the chosen dependency version."""
        key = client, dependency, index
        if key not in self.client_masks:
            # Only inspect versions that actually mention this dependency.
            bits = self.requires_mask[client][dependency]
            allowed = self.allowed[client]
            while bits:
                bit = bits & -bits
                lo, hi = self.edges[client, bit.bit_length() - 1][dependency]
                if not lo <= index < hi:
                    allowed &= ~bit
                bits ^= bit
            self.client_masks[key] = allowed
        return self.client_masks[key]

    def _alone(self, did, p, i):
        running = self.running[did]
        fixed = self.selected[did]
        for q, (lo, hi) in self.edges[p, i].items():
            if not lo <= fixed.get(q, running[q]) < hi:
                return False
        for q, (lo, hi) in self.incoming[did].get(p, ()):
            if q not in fixed and not lo <= i < hi:
                return False
        for q, j in fixed.items():
            bound = self.edges[q, j].get(p)
            if bound and not bound[0] <= i < bound[1]:
                return False
        return True

    def find(self, did, root, targets, limit):
        if root in self.selected[did] or not targets or not limit:
            return None
        if not self.left and not self.free[root]:
            return None
        allowed = self._newer(did, root)
        if not self.left:
            allowed &= self.free[root]
        if not allowed:
            return None
        # Preserve the caller's preference order, including oldest-first
        # when walking single upgrades for the starting policy.
        for i in targets:
            if allowed & (1 << i):
                if self._alone(did, root, i):
                    return {root: i}
                if limit > 1:
                    break
        else:
            return None

        options = [i for i in targets if allowed & (1 << i)]
        try:
            return self._local(did, root, options, limit)
        except _NeedPropagation:
            # Restart with every candidate. Exhausting local trials says
            # nothing about whether the requested upgrade is feasible.
            return self._exact(did, root, options, limit)

    def _local(self, did, root, targets, limit):
        running = self.running[did]
        fixed = self.selected[did]
        incoming = self.incoming[did]
        extra = {}
        trials = self.LOCAL_TRIALS

        def compatible(p, i):
            for moved in (fixed, extra):
                for q, j in moved.items():
                    bound = self.edges[q, j].get(p)
                    if bound and not bound[0] <= i < bound[1]:
                        return False
            return True

        def search(p, options, budget, pending):
            nonlocal trials
            for i in options:
                trials -= 1
                if trials < 0:
                    raise _NeedPropagation
                cost = 0 if self.free[p] & (1 << i) else 1
                if cost > budget:
                    continue
                # Check requirements on p from previously selected releases.
                if not compatible(p, i):
                    continue
                todo = pending.copy()
                # A broken edge touching a chosen release forces its other
                # endpoint to move. Intersect all bounds on forced targets.
                for q, (lo, hi) in self.edges[p, i].items():
                    j = extra.get(q, fixed.get(q, running[q]))
                    if lo <= j < hi:
                        continue
                    if q in extra or q in fixed or j >= hi:
                        break
                    choices = todo.get(q)
                    if choices is None:
                        choices = self._newer(did, q)
                    choices &= (1 << hi) - (1 << lo)
                    if not choices:
                        break
                    todo[q] = choices
                else:
                    for q, (lo, hi) in incoming.get(p, ()):
                        if q not in extra and q not in fixed and not lo <= i < hi:
                            if q not in todo:
                                todo[q] = self._newer(did, q)
                            todo[q] &= self._clients(q, p, i)
                    if not todo:
                        return {**extra, p: i}
                    if len(extra) + 1 + len(todo) > limit:
                        continue
                    remaining = budget - cost
                    if len(todo) > remaining and sum(
                            not mask & self.free[q] for q, mask in todo.items()) > remaining:
                        continue
                    q = min(todo, key=lambda k: todo[k].bit_count())
                    bits = todo.pop(q)
                    if not remaining:
                        bits &= self.free[q]
                    if not bits:
                        continue
                    extra[p] = i
                    choices = (j for j in range(bits.bit_length() - 1, -1, -1)
                               if bits & (1 << j))
                    result = search(q, choices, remaining, todo)
                    if result:
                        return result
                    del extra[p]
            return None

        return search(root, targets, self.left, {})

    def _exact(self, did, root, targets, limit):
        if self.links is None:
            self._build_links()
        running = self.running[did]
        fixed = self.selected[did]
        if did not in self.near:
            self.near[did] = {
                p: [(q, rows, self.memo[p, q]) for q, rows in self.links[p].items()
                    if q in running] for p in running
            }
        stay = {p: 1 << running[p] for p in running}
        start = self.base.get(did)
        if start is None:
            start = {p: 1 << fixed[p] if p in fixed else stay[p] | self._newer(did, p)
                     for p in running}
            if not self._settle(did, start, stay, list(start)):
                return None
            self.base[did] = start
        domains = start.copy()
        domains[root] &= sum(1 << i for i in targets)
        if not domains[root]:
            return None
        free = {p: self.free[p] | stay[p] for p in domains}

        def solve(values, queue):
            # Arc consistency. Two unchanged endpoints can keep a broken
            # requirement, but any changed endpoint must satisfy both sides.
            while True:
                if not self._settle(did, values, stay, queue):
                    return None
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

        return solve(domains, [root])

    def _settle(self, did, values, stay, queue):
        near = self.near[did]
        waiting = set(queue)
        while waiting:
            p = waiting.pop()
            mask = values[p]
            still = mask & stay[p]
            for q, rows, cache in near[p]:
                other = values[q]
                support = cache.get(mask)
                if support is None:
                    support, bits = 0, mask
                    while bits:
                        low = bits & -bits
                        support |= rows[low.bit_length() - 1]
                        bits ^= low
                    cache[mask] = support
                if other & ~support:
                    reduced = other & (support | stay[q]) if still else other & support
                    if reduced != other:
                        if not reduced:
                            return False
                        values[q] = reduced
                        waiting.add(q)
        queue.clear()
        return True

    def add(self, did, moves):
        self.base.pop(did, None)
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
            bundle = None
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
            groups[group].append((did, options, bundle))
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
        for did, options, bundle in sorted(groups[group]):
            # Ranking ran against an empty plan. With no local changes,
            # a previously valid set still fits if its full cost fits.
            if bundle and not plan.selected[did] and len(bundle) <= plan.left:
                plan.add(did, bundle)
                continue
            limit = len(plan.running[did]) if group in required else 1
            moves = plan.find(did, package, options, limit)
            if moves:
                plan.add(did, moves)
    return plan.result(releases)
