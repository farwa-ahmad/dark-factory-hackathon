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


def choose_upgrades(day, slots, deployments, releases, advisories, exposures,
                    yanked, freezes):
    """Rank slots by combined benefit to their eligible deployments."""
    if not slots:
        return []
    notices = defaultdict(list)
    for aid, adv in advisories.items():
        notices[adv["ecosystem"], adv["package"]].append((aid, adv))

    eligible = defaultdict(list)
    for did, dep in deployments.items():
        wait = _wait(day, dep["windows"], freezes.get(did, ()))
        if wait:
            for package, version in dep["packages"].items():
                eligible[package].append((did, version, wait, dep["criticality"]))

    groups = defaultdict(list)
    benefits = defaultdict(int)
    required = set()
    for package, rows in eligible.items():
        eco, _ = package
        versions = releases[package]
        available = [i for i, v in enumerate(versions) if (package, v) not in yanked]
        if not available:
            continue
        latest = available[-1]
        states, weights = _catalogue(eco, versions, notices[package], day)
        positions = {order(eco, v): i for i, v in enumerate(versions)}
        targets = sorted((states[i][0], -i, states[i][1]) for i in available)
        choices = {}
        for did, version, wait, criticality in rows:
            pos = positions[order(eco, version)]
            if pos >= latest:
                continue
            current, mask = states[pos]
            if mask:
                # Prefer newest on ties. Count new exposures against the gain.
                if pos not in choices:
                    choices[pos] = next((t for t in targets
                                         if -t[1] > pos and mask & ~t[2]), None)
                target = choices[pos]
                if target is None:
                    continue
                residual, neg_index, remaining = target
                index = -neg_index
                gain = (current - residual) * (wait + 2)
                closed = mask & ~remaining
                for aid, (bit, price) in weights.items():
                    if closed & bit:
                        due = exposures[did, aid]["fix_by"]
                        late_days = max(0, day + wait - max(day, due + 1))
                        gain += 4 * late_days * price
            elif not states[latest][1]:
                # Safe preventive upgrades can join an existing group for free.
                index = latest
                gain = 1
            else:
                continue

            group = (package, index, did if eco == "plain" else "")
            groups[group].append(did)
            benefits[group] += criticality * gain
            if mask:
                required.add(group)

    # Even zero-weight closures take precedence over purely preventive slots.
    ranked = sorted(groups, key=lambda g: (g not in required, -benefits[g], g))
    return [(did, package, releases[package][index])
            for package, index, owner in ranked[:slots]
            for did in sorted(groups[package, index, owner])]
