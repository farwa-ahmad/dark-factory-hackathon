"""Rank patch opportunities by the cost of waiting for another window."""

from bisect import bisect_left
from collections import defaultdict


def _version(v):
    return tuple(map(int, v.split(".")))


def _catalogue(versions, notices, day):
    """Sweep range boundaries once per package, including overlapping ranges.

    Each bit represents one advisory. The mask distinguishes zero-weight
    closures and disjoint affected intervals even when totals coincide.
    """
    keys = [_version(v) for v in versions]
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
            start = bisect_left(keys, _version(low)) if low else 0
            end = bisect_left(keys, _version(high)) if high else len(keys)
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


def choose_upgrades(day, slots, deployments, releases, advisories, exposures):
    """Return unique deployment/package upgrades without mutating service state."""
    if not slots:
        return []
    notices = defaultdict(list)
    for aid, adv in advisories.items():
        notices[adv["package"]].append((aid, adv))

    eligible = defaultdict(list)
    for did, dep in deployments.items():
        if day % 7 not in dep["windows"]:
            continue
        wait = min((w - day) % 7 or 7 for w in dep["windows"])
        for package, version in dep["packages"].items():
            if releases[package][-1] != version:
                eligible[package].append((did, version, wait, dep["criticality"]))

    patches, preventive = [], []
    for package, rows in eligible.items():
        versions = releases[package]
        states, weights = _catalogue(versions, notices[package], day)
        positions = {v: i for i, v in enumerate(versions)}
        # Prefer the newest version at equal residual risk. A new exposure
        # counts against the gain even if the upgrade closes several others.
        targets = sorted((cost, -i, mask) for i, (cost, mask) in enumerate(states))
        choices = {}
        for did, version, wait, criticality in rows:
            pos = positions[version]
            current, mask = states[pos]
            if not mask:
                if not states[-1][1]:
                    preventive.append((-criticality, did, package, versions[-1]))
                continue
            if pos not in choices:
                choices[pos] = next((t for t in targets
                                     if -t[1] > pos and mask & ~t[2]), None)
            target = choices[pos]
            if target is None:
                continue
            residual, neg_index, remaining = target
            # Include a modest queueing allowance for a busy next window.
            gain = (current - residual) * (wait + 2)
            closed = mask & ~remaining
            for aid, (bit, price) in weights.items():
                if closed & bit:
                    due = exposures[did, aid]["fix_by"]
                    late_days = max(0, day + wait - max(day, due + 1))
                    gain += 4 * late_days * price
            patches.append((-criticality * gain, did, package, versions[-neg_index]))

    # Keep even net-negative closures ahead of optional preventive upgrades
    # so no required opportunity can be skipped when capacity is available.
    selected = sorted(patches)[:slots]
    if len(selected) < slots:
        selected.extend(sorted(preventive)[:slots - len(selected)])
    return [(did, package, version) for _, did, package, version in selected]
