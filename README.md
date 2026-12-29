# Multi-Agent Research Assistant

I built this to answer a practical question: when a multi-agent job fails halfway through, do you have to pay to run the finished parts again?

Here, you do not. A planner agent breaks a research question into sub-questions, a researcher agent gathers cited findings for each one, and a writer agent composes a markdown report. An orchestrator runs them as checkpointed steps and saves state to JSON after every completed step. If the process crashes, `resume` skips the completed steps, reuses their stored results, and continues exactly where it stopped.

It runs offline with no API key. The default text provider is extractive: it selects sentences from the source documents instead of generating new text, so every finding in the report carries a citation you can check. A real LLM can plug in behind the same provider interface later. I did not fake model output to make the demo look smarter than it is.

Python 3.11+, standard library only.

## Architecture

```text
                        +----------------------+
   question ----------> | Orchestrator         |
                        | - step graph         |
                        | - retry + backoff    |
                        | - failure injection  |
                        +----+-----------+-----+
                             |           |
              runs steps     |           |  saves after every step
                             v           v
   +----------+   +-------------+   +-------------------+
   | Planner  |   | Researcher  |   | Checkpoint store  |
   | question |   | findings +  |   | state.json        |
   | -> sub-  |   | citations   |   | (atomic writes)   |
   | questions|   +------+------+   +-------------------+
   +----------+          |
                    +----v-----+
                    |  Writer  |----> report.md (cited)
                    +----------+

   Sources: local corpus directory (.md/.txt), optional URLs via urllib.
   Text backend: TextProvider protocol, extractive implementation by default.
```

Step graph for one job:

```text
plan -> [sources] -> research:1 -> research:2 -> research:3 -> research:4 -> write
```

The `sources` step only exists when you pass `--url`. Fetched documents are stored in the checkpoint, so a resume never re-fetches them.

## How resume works, and why it saves money

Each step has a stable id (`plan`, `research:2`, `write`, ...) and a recorded result in `state.json`. Before a step runs, the orchestrator saves the state with that step marked running and its execution count incremented. When the step finishes, the result is saved before the next step starts. Writes are atomic (temp file, fsync, rename), so a crash mid-write leaves the previous checkpoint intact.

On resume, completed steps are skipped and their stored results are reused. Only the step that was in flight, and the steps after it, run again.

That is the money point. In a paid system, the planner and researcher steps are where the API calls and the waiting happen. If step 5 of 6 fails, a naive rerun pays for steps 1 to 4 a second time. With checkpoints, the rerun cost is only the unfinished tail. The demo below proves it with execution counts and completion timestamps from the state file, not with a claim.

Transient failures are handled separately from crashes: a step that raises a transient error (network blip, timeout, HTTP 5xx on a source URL) is retried with exponential backoff, up to 3 attempts. Permanent errors fail immediately and leave a checkpoint you can resume after fixing the cause.

## Quickstart

```bash
git clone <this-repo>
cd multi-agent-research-assistant
python -m pip install -e .

# Run the crash-and-resume demo
python scripts/demo.py

# Or run a job yourself
research-assistant run \
  --question "Should a homeowner in a cold climate install a heat pump?" \
  --corpus sample_corpus \
  --state runs/job/state.json \
  --report runs/job/report.md

# Crash it on purpose, then resume
research-assistant run \
  --question "Should a homeowner in a cold climate install a heat pump?" \
  --corpus sample_corpus \
  --state runs/job/state.json \
  --report runs/job/report.md \
  --fail-at researcher:2

research-assistant resume --state runs/job/state.json --report runs/job/report.md
research-assistant status --state runs/job/state.json
```

No install is strictly required: `PYTHONPATH=src python -m research_assistant ...` works too.

Optional URL sources:

```bash
research-assistant run \
  --question "Your question" \
  --corpus sample_corpus \
  --url https://example.com/some-article \
  --state runs/job/state.json \
  --report runs/job/report.md
```

## Demo walkthrough

`python scripts/demo.py` runs the sample question over the 12-document sample corpus on residential heat pumps, injects a crash at researcher step 2, then resumes and compares execution counts and completion timestamps before and after. Real output from my machine (timestamps will differ on yours):

```text
Question: Should a homeowner in a cold climate install a heat pump?
Run 1: starting, with a simulated crash at researcher:2 ...
Run 1 crashed as injected: simulated crash at step research:2
Checkpoint after crash: 2 step(s) complete: ['plan', 'research:1']
  plan         complete  executions=1
  research:1   complete  executions=1
  research:2   failed    executions=1
Run 2: resuming from checkpoint ...
Final status: complete
  plan         complete  executions=1 completed_at=2026-12-28T10:01:57.466+00:00
  research:1   complete  executions=1 completed_at=2026-12-28T10:01:57.494+00:00
  research:2   complete  executions=2 completed_at=2026-12-28T10:01:57.619+00:00
  research:3   complete  executions=1 completed_at=2026-12-28T10:01:57.651+00:00
  research:4   complete  executions=1 completed_at=2026-12-28T10:01:57.680+00:00
  write        complete  executions=1 completed_at=2026-12-28T10:01:57.714+00:00
Steps total: 6
Completed steps re-executed on resume: 0
Wall time (crash run + resume): 0.30s
Report: .../runs/demo/report.md
DEMO PASSED: resume continued where the crash stopped, with zero rework.
```

Read the proof this way: `plan` and `research:1` finished before the crash and still show `executions=1` with their original completion timestamps after resume. `research:2` shows `executions=2` because it was the step in flight when the crash hit, so it correctly ran again. Nothing that had finished was redone.

The generated report (`runs/demo/report.md`) has a cited summary, one section per sub-question (background, benefits, risks, practice), and a sources list. A sample finding:

```markdown
- A COP above one means the system delivers more heat than the electrical energy it uses, which is the central efficiency benefit of a heat pump. [03-efficiency-and-cop]
```

## Measured results

Measured locally, Python 3.12, sample corpus of 12 documents:

| Measure | Result |
| --- | --- |
| Steps per job | 6 (plan, 4 research, write) |
| Steps complete at injected crash | 2 of 6 |
| Completed steps re-executed on resume | 0 |
| Crashed step executions | 2 (1 crashed attempt + 1 resumed) |
| Wall time, crash run + resume | 0.30s |
| Findings in report | 20 (5 per section), each cited |
| Sources cited | 10 of 12 documents |
| Tests | 16, all passing, about 0.08s |

## Design decisions and tradeoffs

- **JSON checkpoint, not a database.** One file per job is easy to inspect, copy, and debug, and atomic rename makes it crash-safe. The tradeoff is no concurrent writers: two processes resuming the same job at once would race. For a single-operator research job that is acceptable; a queue-backed version would move state into SQLite or Postgres.
- **Extractive by default.** Quoting source sentences keeps every claim traceable and the whole system deterministic and free to run. The tradeoff is report quality: keyword scoring sometimes picks a relevant-but-generic sentence, and the summary reads like excerpts, because it is excerpts. The `TextProvider` protocol in `providers.py` is the seam where an LLM provider would replace selection with synthesis, and the checkpointing would then be protecting real API spend.
- **Fixed research facets.** The planner always asks background, benefits, risks, and practice. That is predictable and testable, but it will not adapt to a question that needs different angles. A model-backed planner could generate facets per question behind the same step interface.
- **Idempotent steps with stored results.** A step is skipped only when its result is in the checkpoint. If you delete the report after completion, resume rewrites it from the stored writer result without re-running the writer.
- **Failure injection is a first-class flag.** `--fail-at researcher:2` exists so resume behaviour is demonstrable and tested, not asserted. The injection is recorded in state, so resuming with the same flag does not crash the job twice.

## Limitations

- Keyword scoring is not semantic search. Synonyms the corpus does not use will be missed, and findings are only as good as the documents you give it.
- The sample corpus is 12 short documents I wrote for the demo. It demonstrates the mechanics; it is not a substitute for real sources.
- URL fetching strips HTML with a simple parser. JavaScript-rendered pages, paywalls, and PDFs are out of scope.
- No parallel step execution. Research steps run in order, which keeps checkpointing simple and the proof readable.
- One writer per checkpoint file, as noted above.

## Roadmap

- LLM provider implementation behind `TextProvider`, with per-step token and cost recording in the checkpoint so resume savings are reported in dollars, not just steps.
- Embedding-based retrieval as an alternative researcher backend.
- Parallel research steps with a locking checkpoint store.
- A `diff` command showing what changed between two runs of the same question.

## Tests

```bash
python -m unittest discover -s tests -v
```

34 tests cover the original 16 areas plus the service/API layer: job registry, list/filter/paginate, crash/resume over HTTP, finding search, storage and config. Original coverage: planner decomposition, cited findings, report citations, checkpoint save/load, retry and backoff behaviour, failure injection plus resume end to end, resume of a completed job re-executing nothing, and transient step failure recovery. CI runs them on Python 3.11 and 3.12, plus the demo.

## License

MIT. See [LICENSE](LICENSE).

## Service layer, API and history (deepened 2026-12-29)

I deepened this from a core-plus-CLI project into a layered service,
without changing the core behaviour above:

```mermaid
flowchart TD
    CLI[CLI] --> SVC[service.py]
    API[api.py HTTP JSON] --> SVC
    SVC --> CORE[core engine]
    SVC --> DB[(SQLite history)]
```

Quickstart:

```bash
make test                                   # 34 tests
PYTHONPATH=src python3 -m research_assistant serve --port 8002
curl -s localhost:8002/health
docker compose up --build                   # non-root, healthchecked
```

Docker build and run verified Dec 29, 2026: image `williekay/multi-agent-research-assistant:local` built from this Dockerfile and the container health endpoint returned 200.

Endpoints: `GET /health`, `GET /metrics`, `POST /jobs`, `GET /jobs?status=&q=&limit=&offset=`, `GET /jobs/{id}`, `POST /jobs/{id}/resume`, and more
in [docs/api.md](docs/api.md). Architecture notes:
[docs/architecture.md](docs/architecture.md). Config is env/JSON
(`RESEARCH_*`, see `.env.example`); logs are structured JSON;
errors are typed with stable codes.

Real output from my re-run:

```text
crashed  [('plan','complete',1), ('research:1','complete',1), ('research:2','failed',1)]
complete [('plan',1), ('research:1',1), ('research:2',2), ('research:3',1), ('research:4',1), ('write',1)]
```

Measured: Re-ran 2026-12-29: crash-and-resume demo passes with 0 completed steps re-executed (wall time 0.26s on my machine); the registry demo job over the 12-document synthetic sample corpus completes all 6 steps. The corpus is sample material, not live research.

Design decisions and tradeoffs: The checkpoint JSON stays the source of truth for one job; SQLite is only the registry/index over many jobs, so a crashed job can still be resumed from its file alone. Registry rows are append-only and the latest row wins, which gives me an audit trail for free. Jobs run synchronously in the request: honest for an extractive local pipeline, wrong for a paid LLM backend, and the roadmap says so.

Honest limitations: Synchronous job execution (no queue/worker); one writer per checkpoint; extractive provider only; URL fetching is plain urllib with no readability extraction; no API auth.

Roadmap:

- Background worker queue with job cancellation
- LLM provider with per-step token/cost recording
- Parallel research steps with a locking store
- Report diff between two runs of one question
