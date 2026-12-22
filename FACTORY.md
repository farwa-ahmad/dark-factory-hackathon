# How One Woman Army runs four coding agents

**Farwa Ahmad, solo entrant**  
Starfield Labs Dark Factory Hackathon, Exposure track

In a rehearsal, both coding agents could describe the changes they wanted to make. Neither could write a file. I had checked the working directory in a terminal, but the sessions Band launched for the writers were read-only.

That experience changed what I considered a successful rehearsal. Each writer had to demonstrate that it could stage its own file in the intended checkout. The team also needed a way to finish a test when its author lacked access to the test environment. Both decisions mattered in the competition.

## Why four agents

| Band agent and mandate | Harness, model and effort | Responsibility |
| --- | --- | --- |
| [Factory Lead](mandates/factory-lead.md) | Claude Code, `claude-opus-5-6`, medium | Assigns ownership, settles interface questions, runs development measurements and decides when a stage can advance. |
| [Builder](mandates/builder.md) | Codex, `gpt-6.3-astra`, high | Owns the service, UI, persistence, packaging and integration. |
| [Optimizer](mandates/optimizer.md) | Codex, `gpt-6.3-astra`, medium | Implements a separate change and measures it against a simple baseline, including cases where it might lose. |
| [Verifier](mandates/verifier.md) | Claude Code, `claude-opus-5-6`, medium | Derives expected behavior from the specification before inspecting code. Tests a frozen revision from a clean copy and reports a verdict. |

I kept the UI and API together under Builder so one agent would own the behavior a user sees when a request fails. Optimizer had a separate file and an explicit interface to work against. Verifier could design tests while both authors were still writing code.

Factory Lead managed two shared resources, the Git index and the machine running Docker. It did not have to relay every message. All six pairs of agents exchanged direct mentions in both directions during Stage 1.

### A decision you can trace

Verifier asked what should happen if a valid-looking export contained a changed severity. Factory Lead asked Builder to check a digest before replacing live state. Builder reported that the integrated import path checked the format, encoding and digest. A checksum can detect a changed payload when its digest stays the same. It cannot establish who created the export.

```mermaid
sequenceDiagram
    participant O as Optimizer
    participant B as Builder
    participant L as Factory Lead
    participant V as Verifier
    O->>B: Propose planner inputs and version ordering
    B->>O: Confirm the interface
    V->>L: Flag altered imports and export latency
    L->>B: Require an integrity check before import
    O->>B: Report planner commit 93fbcc8f
    B->>V: Report integrated commit b970eafb
    L->>V: Send full requirements and frozen revision
    V->>L: Confirm all three parts and start review
```

Search [room.json](room.json) by message ID prefix. The interface discussion is in `40115770` and `4cc0eff8`. The import decision is in `5329c04e`, `5e071a90` and `ad67a575`. The diagram condenses these exchanges.

## Reproduce the factory

### 1. Prepare one checkout and a separate evidence directory

The host used Windows, native Git, Ubuntu under WSL2 and Docker Desktop with Linux containers. Use Band Desktop with access to the two model providers. The [official package](https://github.com/band-ai/starfield-buildathon-2026) passed preflight at revision `eaa253c6a54a2c5bb65bc094519f5508f76f1979`.

| Purpose | Windows path in this run |
| --- | --- |
| Challenge inputs, read-only to the team | `C:\dark-factory\starfield-buildathon-2026` |
| Shared Git checkout | `C:\dark-factory\band-work\result` |
| Test scripts, reports and execution lock | `C:\dark-factory\band-work\checks\result` |

To recreate the factory, place the challenge package at the first path and start with a **new, empty** result path. From Ubuntu, with Python 3.12 and Docker available, run the following once.

```sh
cd /mnt/c/dark-factory/starfield-buildathon-2026
python3.12 -m venv "$HOME/.venvs/dark-factory"
. "$HOME/.venvs/dark-factory/bin/activate"
python -m pip install -r harness/requirements.txt
python -m playwright install chromium
python -m harness --help
docker version --format '{{.Server.Os}}'
mkdir -p ../band-work/checks/result
git init -b main ../band-work/result
```

Check that Docker reports `linux` and that Windows and Ubuntu see the same Git checkout. To inspect the submitted implementation instead, use the [README launch instructions](README.md#run-stage-3-locally) with a clone of this repository.

### 2. Configure the four identities

Create one local Band agent per table row. Set the same absolute working directory on all four, attach each matching mandate once and select the listed model and effort. “Lead” in the mandates means Factory Lead. Use each agent's actual Band handle. Review all other active instructions and skills. Keep saved and shared memory empty for a fresh run.

Both writers need to create project files and update the Git index, objects and refs. Check tool access separately from the approval policy. The Windows setup used a project-scoped Codex profile and native Git. The profile kept Git configuration and hooks read-only. Factory Lead and Verifier need access to the external checks directory, Ubuntu and Docker. Keep host settings outside Git.

<details>
<summary>Local Codex profile used for the Windows checkout</summary>

For a compatible Codex installation, the project file is `.codex/config.toml` in a reviewed, trusted checkout. Exclude that file locally through `.git/info/exclude` before creating it. Choose Codex's own settings in Band if using this profile. Confirm the effective settings inside each newly started session.

```toml
approval_policy = "never"
default_permissions = "band-factory"

[windows]
sandbox = "mxc"

[permissions.band-factory]
extends = ":workspace"

[permissions.band-factory.filesystem.":workspace_roots"]
".git" = "write"
".git/config" = "read"
".git/hooks" = "read"
".codex" = "read"
".agents" = "read"

[memories]
generate_memories = false
use_memories = false
```

The service itself runs in Docker without this profile.

</details>

### 3. Rehearse the operations that can stop the team

In a disposable practice checkout, have each writer create a unique file, stage only that file, inspect the index, unstage it and remove its own file. Confirm the original tree and HEAD. Test an actual commit from each author during a rehearsal. Repeat the access check when a workspace changes.

Check direct mentions and replies between agents. Have Factory Lead read an authorized sample specification. Test a loopback container, lock contention and cleanup from the seats that will run checks. Have Verifier launch a browser. Use fresh sessions in a different room for the submitted run.

### 4. Dispatch and review

The dispatch in message `0fe50ff5` authorized the ordered stages once. It identified the inputs, output paths, acceptance conditions and deadline. Only the current specification could be opened. The five-minute allowance applied to optional polish. Measuring plan quality and checking required behavior remained core work.

1. **Confirm the handoff.** Factory Lead includes the complete assignment and applicable specifications in numbered messages. Each recipient confirms every part under the same ID. Builder reported two parts at 19:39:10 PKT and confirmed all three 15 seconds later. Waiting for the last part avoided a duplicate assignment.
2. **Separate the commits.** Factory Lead grants one author exact paths and an expected parent. The author inspects the index and commits only its work. Optimizer committed `planner.py` at `93fbcc8f79586aa19d74f70e3a6964ead902660c`. Builder committed the other six files on top at `b970eafb8631263752a06196444a7c52e4c6aa15`.
3. **Freeze and check.** Factory Lead sends the complete task again with the integrated hash. Verifier launches a clean copy and runs independent cases and the published harness. A failure goes to the owner with expected and observed results. A change requires a new commit and a fresh review.
4. **Advance in order.** Factory Lead requires a matching stage claim and Verifier's approval on the same revision. Builder copies the accepted directory forward and leaves earlier stages intact. If the team cannot proceed, it records the blocker and last verified result.

### 5. Keep measurements separate

One agent holds the execution turn at a time. The owner uses a shared lock and a fresh report path. For example, from the challenge checkout in Ubuntu with the virtual environment active, set `n` to the current authorized stage.

```sh
n=1
checks=/mnt/c/dark-factory/band-work/checks/result
repo=/mnt/c/dark-factory/band-work/result
out=$(mktemp -d "$checks/run-XXXXXXXX") || exit 1
flock -n -E 75 "$checks/.band-run.lock" python -B -m harness run \
  --track exposure --repo "$repo" --stage "$n" --mode isolated --out "$out/report"
```

If the lock is busy, leave the running job alone. If a job goes into the background, keep the turn and follow that job until its children and cleanup finish. Check side effects before retrying an interrupted write.

In Stage 1, Verifier grouped functional, randomized and crash checks under one lock and ran them concurrently in separate containers. This departed from the requested one-check-at-a-time schedule. Verifier ran the performance suite separately. The two runs answered different questions.

## What failed during the run

| Incident | Recovery | Room evidence |
| --- | --- | --- |
| Optimizer could write the planner but could not create a directory outside the checkout. | Optimizer sent the comparison scripts in Band. Factory Lead ran them and returned the measurements. Optimizer committed its own code. | `ec0fdacc`, `7e753bce`, `64981091`, `e90f6682` |
| Windows denied Builder access to WSL. | Builder released the turn and sent its test. Factory Lead ran it, including the case with 180,000 open exposures. Builder retained authorship. | `54290b4c`, `512ddd2a`, `f966ad7b` |
| Builder received a stale grant after releasing its turn. | Builder asked before acting. Factory Lead confirmed that Verifier now held the machine and prevented an overlapping run. | `ee985a42`, `f966ad7b` |

## The decision to keep the planner

The starting policy ranks today's open exposures by weight. Optimizer's planner also considers how long a deployment will wait before the next maintenance window. Factory Lead ran both policies against the same six 90-day simulations in process. The candidate stayed unchanged. The three designated confirmation seeds ran in the same batch.

| Seed | Starting loss | Planner loss | Reduction |
| ---: | ---: | ---: | ---: |
| 381 | 56,862,825 | 27,593,447 | 51.47% |
| 629 | 78,333,779 | 38,328,531 | 51.07% |
| 872 | 58,150,085 | 33,523,388 | 42.35% |
| 1327 | 57,315,149 | 32,798,629 | 42.77% |
| 2981 | 68,111,411 | 29,940,005 | 56.04% |
| 3407 | 78,641,446 | 43,338,912 | 44.89% |
| **Total** | **397,414,695** | **205,522,912** | **48.29%** |

The reduction is `1 − (total planner loss / total starting loss)`. Factory Lead also played seed 1327 over HTTP. It produced the same loss of 32,798,629 and passed the audit.

**Where it lost.** In a synthetic last-day case, one patch slot was available. The planner fixed the weekly item worth 50 and left the daily item worth 80. The starting policy left only 50. There was no time left for the longer wait to matter. Factory Lead kept the candidate because it reduced loss in every full quarter tested. The slowest planner call took 16.73 ms against 16.10 ms for the starting policy. See `f7d587aa`, `bce1f13d`, `64981091` and `0709e2db`.

## When the published checks missed a failure

**Stage 2 startup.** All 20 published checks passed. Verifier copied the instructions exactly and saw six connection resets in six cold starts. Docker could accept a connection before the service was ready. Builder changed the retry option in the documented health check. On the new commit Verifier observed five successful starts in five attempts and all 20 checks passed again. Rejection to approval took 2 minutes 57 seconds. See `053cae2f` and `67b80dca`. The frozen Stage 1 instructions still have this immediate health check caveat.

**Stage 3 planning.** A first repair reduced peak planning CPU time on one simulated quarter from 9,863 ms to 164 ms. The harness claimed Stage 3. Verifier then generated dense fleets with 300 deployments, 3,000 releases and 600 advisories. Four HTTP requests took 1.30 to 2.54 seconds each against a one-second limit. Verifier rejected the revision.

Optimizer changed only the planner, computing compatibility information on demand and reusing valid upgrade bundles for unchanged deployments. Builder confirmed integration. Verifier repeated the same four cases in 0.23 to 0.32 seconds each. The slowest of 11 dense cases tested individually was 0.906 seconds. Contention still pushed some runs over a second. See `840ebca7`, `9b6b1751`, `25abdbd3`, `85337829` and the timing correction `4f3504b9`.

**Verifier checked its own test.** An apparent import hang came from a reused connection with a three-second timeout. Verifier reproduced it at 3.008 seconds and corrected the diagnosis. The full performance run passed 391/391 checks with 50 requests in flight. Full-size quarters were tested in process. The final HTTP quarters used default size. The last-day tradeoff described above was not retested in Stage 3.

## Time, interventions and usage

On 22 December 2026 the first agent message arrived at 19:38:29 PKT. Stage 1 finished after 16 min 06 s, Stage 2 after 41 min 00 s, and Stage 3 at 21:35:11. Total elapsed time between agent messages was **1 h 56 min 42 s**, including pauses. The full interval from my dispatch was 1 h 58 min 15 s. Two Stage 3 repairs and independent reviews consumed most of the remaining time. Stage 4 stayed unopened.

I extended the original time budget after Lead stopped and later sent a reset and resume message. Both messages remain in the room at `dd4ddebf` and `c836b480`. The agents selected the repairs. The final report is `db02f65b`. The last verified application commit is `b0000fe0cffba1115762eeda0baae07940f53791`.

### Model consumption

| Model | Sessions | Input | Cache writes | Cache reads | Output |
|---|---:|---:|---:|---:|---:|
| claude-opus-5-6 | 2 | 614 | 1,611,642 | 61,292,645 | 451,302 |
| gpt-6.3-astra | 2 | 445,767 | 0 | 40,450,716 | 72,847 |
| Total | 4 | 446,381 | 1,611,642 | 101,743,361 | 524,149 |

The [official usage file](usage.json) reports provider counters from Windows. The original challenge price table had no row for either exact model ID. Token usage is measured. A separate dollar charge for this run is unavailable.
