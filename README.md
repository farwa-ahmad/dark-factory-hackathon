# Dark Factory Hackathon · Exposure

**One Woman Army** · Farwa Ahmad · Solo entry

A fleet has one patch slot left. One vulnerable deployment can be patched again tomorrow. Another will have to wait a week. Which gets the slot?

The service uses inventory reports, advisories, version constraints and maintenance windows to recommend a daily plan. A later scan establishes what actually changed. The [dashboard](stage-3/dashboard.html) lets an operator inspect exposures across the fleet.

## Verified through Stage 3

| Service and startup instructions | What changed | Published checks | Accepted revision |
|---|---|---:|---|
| [Stage 1](stage-1/RUN.md) | Inventory, exposure tracking and daily upgrade plans | 8/8 | `b970eafb` |
| [Stage 2](stage-2/RUN.md) | Four package ecosystems, shared slots, freezes and a dashboard | 12/12 | `d05079e8` |
| [Stage 3](stage-3/RUN.md) | Dependencies, coordinated upgrades and historical queries | 6/6 | `b0000fe0` |

Verifier passed all 26 published checks on the final revision. In six fresh paired simulations, Stage 3 reduced average loss relative to the starting policy by 70.7% on standard, 78.2% on shared and 77.4% on staggered profiles. These are local comparisons. The organizers use separate tests and simulations. Stage 4 stayed unopened when time ran out.

## Run Stage 3 locally

From the repository root with Docker running and port 8080 available, run the following in Bash.

```sh
docker build -t exposure-s3 ./stage-3
docker run -d --name exposure-s3 -e PORT=8080 -p 127.0.0.1:8080:8080 exposure-s3
curl --fail --retry 10 --retry-all-errors --retry-delay 1 http://127.0.0.1:8080/health
```

Wait for HTTP 200. Follow [Stage 3 setup](stage-3/RUN.md) for initialization and credentials. Open [the local dashboard](http://127.0.0.1:8080/dashboard). Keep this test service on loopback. Exported test data can contain credentials. Remove the demo and its container state with `docker rm -f exposure-s3`.

## Inspect the work

- [Factory design and evidence](FACTORY.md) explains the four [mandates](mandates/), handoffs, failures and recovery.
- [Full Band room](room.json) records the work. Search for `S3-REVIEW-02`, `S3-FIX-02` and `S3-REVIEW-03` to follow the rejected planner and its repair.
- [Model usage](usage.json) records measured tokens. The packaging commit adds documentation and evidence after the last application commit.
- [Planner](stage-3/planner.py), [fleet state](stage-3/fleet.py) and [journal](stage-3/journal.py) contain the decision logic and persistence.

From the separate [official challenge checkout](https://github.com/band-ai/starfield-buildathon-2026/blob/main/docs/participant-guide.md) with its environment active, adjust the repository path as needed.

```sh
python -m harness check ../band-work/result --track exposure
python -m harness run --track exposure --repo ../band-work/result --all --mode isolated
```
