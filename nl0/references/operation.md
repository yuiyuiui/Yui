# Installed skill operation

For a new public case, the job snapshot pins the route in [workflow.json](../../workflow/workflow.json). See the [workflow guide](../../workflow/SKILL.md) for the native CLI, final directory tree, explicit verification, optional stage breakpoints and operator attachments. After complete cleanup the four artifacts remain in `RUN/delivery`. For a stopped or interrupted case, read its actual phase and scope in `run.json`. Only current-format cases are supported.

This reference is for the invoking agent/operator, not an additional proof step.
All executable paths are relative to the installed skill, independent of the
Yui repository. Keep case materials and outputs outside the installation.

## Request and configuration

Formalization goal is separate from the stage track. Keep `conditional` as the
default, including `--track full`. For an explicit complete/unconditional request
use `--track full --formalization unconditional` and follow
[basis preparation and discharge](basis.md). It uses the project's stage profiles
and worker settings.
Class-4 choices use `yui.py basis-decision RUN --incident ID --action
stop|continue|accept-conditional`, only after the actual user selects an action.
Show exact residuals and their retained source evidence. This choice is separate
from B-final decisions and never silently downgrades an unconditional goal.
Supported operational continuations preserve the original goal and prepared
basis; they do not rerun 2basis or ask for residual approval again.
For unconditional delivery include `b2lean/Proof.lean`, export `YuiClosed.P`,
the final `check.json`/`report.json`, and any `b2lean/warn.json`/`warn.md`.
The conditional intermediate receipt alone cannot close this goal.

The invoking agent identifies the explicit proof files and requested track:
`nl0` (NL0 + Audit A), `full`, `translate` (accepted NL0 onward), or `audit-b`
(existing native build, fresh semantic review only). Ask about genuinely ambiguous
scope; never add Lean work to an explicitly NL0-only request. Read only explicitly
provided files and relevant rules. A directory input selects its `problem.md`,
not all neighboring documents. Extra sources are explicit `--material` inputs.
Text/TeX/Markdown is copied exactly; PDF extraction uses `pdftotext -layout` or a disclosed pypdf fallback and
binds both original bytes and extracted text. An unreadable/scanned PDF needs an
explicitly checked text transcription before model execution.
After intake, execution and recovery read the checked copies under `RUN/inputs`.
Moving the originals does not invalidate a prepared run. Independently accepted
cross-run proof evidence remains bound where it is consumed.
The invoking agent checks that mathematical notation survives extraction before
freezing it as the supplied proof; a successful pdftotext exit is not a fidelity
judgment. Use an explicitly checked text source when the extraction is ambiguous.

### Project configuration

On the first `prepare` or `run`, Yui creates `.yui/yui-config.json` under the
input directory. An existing `yui-config.json` at the project root remains
readable in place. If both exist, the file in `.yui/` takes precedence. Nested inputs reuse the nearest existing project configuration up to the
Git root. To select the project for a new nested input explicitly, pass
`--project-dir /path/to/project`.
To edit settings before the first run, use
`yui.py init-config /path/to/project --carrier agy`. Use `agy` for Antigravity
CLI, `opencode` for OpenCode or `codex` for Codex. A new project with no
explicit choice and old files missing `carrier` both default to Codex.
Run [setup](../../setup/README.md) and `doctor` for that carrier first.
All three commands preserve an existing file. A conflicting CLI selection
stops preparation. To compare carriers use distinct `--project-dir` values,
or change the carrier and its model settings together for future runs.
Each input in a batch uses its own project unless an explicit project directory
is shared.

Codex and Antigravity projects start with saved local choices or the factory
defaults on a fresh installation. OpenCode projects start with null model IDs.
`model` supplies the NL0 model settings;
`phase_models.nl0_to_lean` supplies the Lean settings. The six entries in
`stages` accept independent overrides of `id`, `reasoning_effort`, `speed`
and `automatic_fallback`. Empty entries inherit the corresponding defaults.
For example, on a compatible Codex model, set both base efforts to `xhigh` and edit the generated entry
`"2basis": {"reasoning_effort": "max"}` to use max for every foundation role,
including its private Lean workers. The other stage keys are `nl0`, `audit-a`,
`nl02lean`, `audit-b` and `b2lean`. The native carrier supports standard
speed and checks active model/effort availability without fallback.

Explicit CLI model options set the base profile for this run. Stage-specific
settings take precedence. CLI limits override their project values for that
run. New files record explicit initial choices; later runs never overwrite an
existing project file. Each prepared run binds its effective settings in
`RUN/runtime/yui-config.json`. Edit the project file for future runs. Execution,
detached workers and supported recovery use the run's bound settings. A bounded
continuation records the time remaining before the original deadline.
The setup command separately records tool, environment and authentication locations.
OpenCode model IDs use `provider/model`. The project selects its providers
and may supply a [session template](#opencode-session-template).
Use `observe RUN` and `errors RUN` to follow a detached Antigravity or
OpenCode case. Its updates stay in the run directory. Only a bound Codex
owner can receive a Codex queue notification.

Full Lean runs seal the graph accepted by Audit A and translate it directly
by default. To request an extra pass over flagged inferences, set
`"refine_audited_graph": true` in the project's `lean` object before preparation.
Only this optional pass uses the post-audit splitting instructions in
[`nl0-format.md`](nl0-format.md). Each split preserves the original boundary.
Audit A must cover the revised graph before sealing it. Pure NL0 skips this pass.

The field accepts JSON booleans only. New preparations use `false` when it is
absent and leave existing project files intact. Prepared runs keep their own
runtime and settings. `continue-graph` inherits the predecessor's frozen value
and defaults to `false` if absent. Resuming at a checkpoint keeps the selected
revision. `resume --repair-assembly` reuses the frozen graph and completed
local proofs without reopening NL0.

Formal tracks also use [per-run Lean/Mathlib selection](lean-environments.md).
Discover and verify local pairs, preserve explicit user paths/versions and ask
once when the choice is missing, incompatible or ambiguous. Pure NL0 needs no
Lean selection. Every private worker inherits its run's profiles and scientific
environment while owning a separate role conversation.

| Requested track | Project model defaults |
| --- | --- |
| NL0 and Audit A only (`nl0`) | NL0 |
| Accepted NL0/Audit A to Lean (`translate`) or Audit B alone (`audit-b`) | Lean |
| Complete workflow (`full`) | NL0 and Lean |

Read the worker count from the project file. Its initial value `auto` uses the current
phase's full node count, R for local Audit A review/repair and T for local Lean
proofs, including shared lemmas and representation conversions. Resolve R after
global acceptance and T from the frozen Lean plan; recompute auto if a reviewed
revision changes either graph. Before a graph exists, report the effective
count as pending rather than guessing a number. There is no fixed fallback.
An explicit N must be a positive integer, including 1 for serial local work,
and caps each separate phase. For several cases, N applies independently to each
case unless different per-case settings were requested.

An `audit-b`-only continuation has no proof queue and needs only its Lean phase
profile, not N. `execute` and supported `resume` reuse an existing job's frozen
settings; they do not recollect values or change a historical worker count.
These configuration questions do not change the scheduling architecture:
Initial/global NL0 authors, global Audit A, preparation, assembly and final acceptance
remain serial. Local R reviewers and their repair authors share N active slots.
Later Lean proofs use their own phase-sized or explicitly capped lane; waiting roles use no slot.

### OpenCode session template

Use `init-config PROJECT --carrier opencode`. Both `model.id` and
`phase_models.nl0_to_lean.id` start at JSON `null`. Ask which `provider/model`
the user wants for the active phases. Use the choice already supplied for
this project when available. A full run needs both IDs. NL0 alone needs only
the first, and translation or Audit B alone needs only the second. For a
single run, `--nl0-model` and `--lean-model` also work. An unset active
model stops preparation before any request. Existing projects and frozen
jobs retain their explicit selections.

The foreground owner checks the requested models,
including stage overrides, against the user's actual OpenCode setup.
Inspect only public provider and model metadata. Confirm that the selected
endpoint belongs to the intended service before sending anything. Do not
start a separate assistant or copy the user's entire client configuration.

For built-in providers, an empty or absent `session_template` normally
suffices. For a relay or another custom service, identify what a fresh
OpenCode session needs to recognize the selected model. Carry the relevant
provider definition, including any required model capabilities and limits,
into the same project file. Adapt this illustrative fragment to the actual
service and set the appropriate model IDs to `example/flash` in this example.

```json
{
  "session_template": {
    "providers": {
      "example": {
        "name": "Example service",
        "package": "@opencode/ai/providers/openai-compatible",
        "settings": {"baseURL": "https://example.invalid/v1"},
        "models": {"flash": {"name": "Flash"}}
      }
    },
    "accounts": {"example": "work"}
  }
}
```

Account labels are optional. The selected service uses its active login
unless a label is specified. Rotate keys through OpenCode. Keep keys,
authorization headers, secrets in URLs, file or environment substitutions,
external packages, permissions and personal tools out of the template.
Use built-in provider packages and saved OpenCode logins. If the service
requires a different integration, report the missing requirement.

Test a new or changed connection with
`doctor --carrier opencode --project-dir PROJECT` after setup. Add `--no-lean`
for NL0 alone. This sends a short synthetic request for each distinct
profile and can use quota. A successful setup with the same project already
performs this check. Pass `--project-dir PROJECT` on `prepare` or `run` when
defining providers so a discovered parent directory cannot redirect a login.
Each worker uses only its selected provider from the frozen configuration.
Edit the project for future runs and retest changed settings.

## Entry commands

The user need not type commands or prepare intermediate files. After [resolving the target](target-selection.md) and collecting
configuration, the invoking agent calls the installed entry. For example:

```sh
python3 -B /path/to/Yui/nl0/scripts/yui.py run /papers/example/proof.md \
  --track full \
  --nl0-model gpt-6.1-sol --nl0-effort high --nl0-speed standard \
  --lean-model gpt-6-luna --lean-effort high --lean-speed standard \
  --max-concurrency 5 --target-file /papers/example/target-selection.json --detach
```

Supply several problem paths to run independent cases together. Each project can
use different model settings in the same batch. For different per-case source
attachments or materials, `prepare` each separately, then use
`execute RUN_A RUN_B`. `prepare` makes no model calls; formal tracks perform an
isolated native environment-compatibility check before freezing the job. `--detach` starts
owned background case processes and returns their exact run paths; a parent
chat Stop is not a verified cancellation of these processes.

Follow the [owner monitoring procedure](owner-observation.md). Verify the
detached process identities and prefer a host-permitted ten-minute scheduled
wakeup. Record its actual ID before ending the owner turn. If scheduling is
restricted, unavailable or unsuccessful, continue the same run with ten-minute
waits in the owning turn and one bounded observation per interval. The entry
records the selected mode for subsequent observation.

For translation pass `--track translate --source /accepted/nl0-case`. This entry
uses the project's Lean profile. Optionally pass `--max-concurrency N` to cap local work. For audit-only pass
`--track audit-b --audit /checked/native-audit-dir`.
An audit-only continuation discloses inherited native evidence and does not
claim a new proof, compilation or cold workflow result.

The public `run`/`prepare` entry uses the project's `max_concurrency` for NL0,
full and translation tracks. Auto resolves independently to the current R/T
node count. An optional positive N limits both separate local phases, not all
model stages. Existing frozen jobs retain their bound settings/runtime.
`--case-concurrency K` separately limits independent cases;
by default the explicitly requested cases may run concurrently. The author, global review, preparation, assembly and Audit B
remain serial within each case. Python controllers occupy no model slot.
Backend/account limits may lower observed concurrency; retain actual outcomes.

`lean.max_processes` limits concurrent native Lean checks within one run.
It accepts a positive integer and defaults to 5 for new and older projects.
Independent runs each have their own limit. Lean's thread count and the model
budget are independent of this setting. A task in `WAITING_FOR_LEAN_SLOT`
can be cancelled and still consumes stage and case time. Its per-call
compiler timeout starts after admission.

## Local output ownership

Default permanent output is `<problem-directory>/rigorous-proof/<run-id>/`:

```text
inputs/                  exact declared documents and extraction provenance
job.json                 immutable request, profiles, runtime/input bindings
runtime/                 owned allowlisted executable/rules/strategy snapshot
runtime-manifest.json    original-to-snapshot hashes, no credentials/memories
.yui-run.json            cleanup ownership marker
execution-status.json    coalesced status/usage/owned-process record
nl0/0001/                first author; later numbers are actual local repairs
audit-a/0001/            corresponding independent actual assessments
nl0-to-lean/preparation/  bounded shared-source decision and any local reviews
nl0-to-lean/0001/         interface, workflow/proof-run, optional assembly repair, optional audit-b-final
audit-b/                 final-review index, or audit-only continuation evidence
repairs/                 actual located diagnostic routing
logs/                    controller lifecycle output
case-result.json         actual acceptance scope and execution qualification
```

New v5/v6 jobs and v3 runtime snapshots do not contain a personal theorem catalog.
Native Mathlib queries save their selected-environment evidence inside the
owning stage; that evidence is not a cross-task theorem directory. Old frozen
jobs retain read-only format compatibility, including the hashes of any old
catalog files. Only their old executable snapshot receives the retired catalog
setting. New stages never discover or consult it.

Only applicable stages are created. Multiple attempts are retained, not
silently overwritten. An explicit `--output` chooses another new directory;
it cannot overwrite an input or write inside the skill. Never create a global
repository results directory, scan parent folders for proof caches or read other
cases. OS temporary sandboxes are registered and retained until their specified successful role handoff or explicit user cancellation; they
are not persistent scientific output. Running several cases adds no files to
their common parent or the example root. Batch summaries are per-run metadata,
never worker-visible mathematical inputs.

Prepared jobs launch their queue/case scripts from the retained `runtime/`, not
the mutable installed checkout. Updates to the installation affect new jobs;
they do not rewrite active snapshot bindings. Keep runtime dependencies with
the evidence. Older jobs lacking snapshots retain their original validation.
Proof round diagnostics and selected retained rounds are documented in
[proof repair](../../nl02lean/references/proof-repair.md).

## Completion and repair

Ordinary `normal` policy organizes authoring, actual Audit A, optional bounded
factoring, interface freeze, the existing proof queue, actual standalone assembly,
native inspection and machine final acceptance against independently reviewed frozen semantics. It never turns a type/schema check
into a mathematical PASS. Unchanged valid Audit A is checked and reused rather
than repeated. A factoring no-op is normal. The existing narrow delta route
leaves consumers with accepted background notes unchanged; it never drops notes
or bypasses their scoped-review requirement to extract a lemma.

Follow the retained global/local roles in review-execution.md. Return complete
global findings to the same author before local dispatch; node-local repair uses
its own separate author. Inherit only exact qualified scopes. Restore global roles
for genuine public-context changes, draining active local work before repair.
A failed global or local Audit A review is bound to the rejected material.
Submitting that material again returns the original findings to the author.
When the same rejection is found during recovery or merge, those findings open
a new repair round and qualified independent reviews are retained. A change to
the relevant proof or evidence permits a fresh review. For a located objection to a protected basis field, see
the explicit `resume RUN --repair-basis` procedure in [the basis workflow](basis.md).

A pre-freeze interface defect returns to the same preprocessing author/reviewer.
After freeze, E/P and their defining meanings cannot be rewritten by local or
connection authors; a genuine frozen-contract defect waits for the user. Native implementation feedback remains inside its current author/proof
stage. A revised target/hypothesis requires the source boundary, never a hidden
change to the accepted task. Supported mathematical obstacles, unresolved source
access/disagreement and execution faults remain visible. Retain the same assigned
author/reviewer through revisions; do not create fresh reviewers just to reroll a
verdict. Unchanged content or repeated evidence alone does not authorize a pause.
Execution has no imposed time,
token or call quota unless the user explicitly requests one.

Explicit `first-pass` policy stops on the first actual nonpass for measurement;
it is not the default user workflow. Developer reviewer calibration is separate
from a case's mathematical review. Calibration tests live in tests/tooling and
do not supply missing mathematical judgments or force every ordinary paper to
run a development exercise campaign first. Calibration status, when measured,
is reported separately; it is not fabricated as a prerequisite receipt.

## Recoverable controller faults

Normal policy repairs ordinary mathematical feedback in its assigned author or
proof stage; an Audit A/B nonpass is not by itself a first-pass stop. Classify
execution failures separately. A verified bookkeeping defect must not force
the proof and all completed independent reviews to be repeated.

Inherited evidence is checked before any remaining review model is called.
If a retained path-to-key index is wrong but the original judgment and matching
source bytes are intact and hash-bound, collection reconstructs a new index,
validates it with the unchanged full checks, and proceeds. It records the old
and new bindings in bookkeeping-repairs.json. This operation changes no theorem,
judgment, source content or acceptance rule and makes no model/native calls.
Missing/tampered evidence, changed context, unqualified execution or a nonpassing
judgment cannot be repaired into a PASS by this route.

After repairing this known defect in an already stopped run, use
`yui.py resume OLD_RUN --repair-evidence --detach`. The guarded entry requires
the recorded index error to be reproducible and all required actual reviews
to be complete and qualified. It restores the unchanged released source through
its bound lineage and inherits completed scopes instead of asking models again.
An unknown program defect preserves the current phase/artifact checkpoint and
requires a verified software fix; it is not a mathematical rejection, permission
to rewrite proof rules, or a reason to replay the whole problem from scratch.

### Inherited probe-directory collisions

Library probes reserve a fresh numbered evidence directory atomically. Existing
normal directories, including inherited receipts and failed probes, are retained
and skipped. A new query returns its actual newly reserved receipt path and hash;
an occupied directory never supplies implicit source approval. Unsafe occupied
paths and unrelated I/O failures remain explicit execution faults, not failed
mathematical judgments. The stage log retains the failing tool and original
exception before cleanup, and the case result preserves that execution cause.

For an old run stopped by the former inherited-directory allocator defect, after
installing and verifying the software repair, an explicitly authorized owner can
prepare a guarded continuation:

```sh
python3 -B /path/to/Yui/nl0/scripts/yui.py resume /paper/rigorous-proof/OLD_RUN --repair-local-tool --prepare-only
```

This narrowly supports a normal-policy NL0 author-repair stage that stopped on
an actual `probe_library` directory collision before any new draft was submitted.
It verifies complete owned PID/start/PGID and group exits, the actual terminal
tool call, the unchanged inherited receipt, the released baseline, frozen input
manifest and exact located review obligations. Unknown faults, live groups,
changed evidence, a partial repair draft or changed configuration are rejected.
The new job starts at the located author-repair boundary; it does not replay
initial authoring, grant Audit A, revive the exited model thread or discard the
old run and costs. Changed contexts require fresh independent review under the
existing exact-scope reuse rules. Inspect the prepared job, then use `execute
NEW_RUN --detach` and the normal host-monitor handoff. The same guarded resume
can dispatch directly with `--detach` when prepare-only inspection is not needed.

## Remote-service recovery

### Exited proof queue after ENOSPC

After the user explicitly requests recovery, use:

```sh
python3 -B /path/to/Yui/nl0/scripts/yui.py resume OLD_RUN --repair-proof-io --prepare-only
python3 -B /path/to/Yui/nl0/scripts/yui.py execute NEW_RUN --detach
```

This narrow route requires verified exits of all owned processes/groups, an
unlimited normal full/unconditional job, actual structured ENOSPC errors in the
frozen local proof phase, intact native input/profile readback and the unchanged
bound source/A/interface. It rejects existing terminal/queue result records,
unknown faults, provenance/isolation failures and protected or source-changing
diagnoses. The old run and all fault/cost records remain unchanged. No old
unverified source or completed review is relabeled.

The new job retains track=full and formalization=unconditional. It inherits the
checked 2basis and Audit A at their exact checkpoint, repeats independent review
of the unchanged interface, and passes saved local submissions to the current
native checker. A separate candidate view replaces no missing historical queue
report. Unfinished authors get only intact own-node drafts/helpers and completed
local diagnostic advice in fresh isolated contexts; historical checks do not
grant acceptance. Current local checks, assembly, machine Audit B and b2lean
remain mandatory. This is a disclosed warm continuation, with new runtime
bindings and separate usage, not resurrection of an exited native thread.

The preparation verifies an actual writable-storage operation. Current free
space does not establish the cause of historical ENOSPC or guarantee future
writes. A truncated input/profile/draft record prevents this exact recovery;
never patch the prior logs or create synthetic PASS/result records to qualify it.

### Cancelled assembly

```sh
python3 -B /path/to/Yui/nl0/scripts/yui.py resume OLD_RUN --repair-assembly --prepare-only
python3 -B /path/to/Yui/nl0/scripts/yui.py execute NEW_RUN --detach
```

Use the original unlimited, normal-policy full/unconditional job cancelled
during assembly or connection repair. Resolve incidents and confirm finalization
and all owned process exits first. Chained recovery jobs are ineligible.
The active source, checked basis, independent interface review and explicit last
round must still agree. Every local proof needs a successful check. A current
repair request, a pending draft or an already accepted assembly cannot qualify.

The new run reads the old checkpoint without editing it and retains prior costs
separately. Audit B can reuse a cited local check only under its original exact
cache key. Missing or incompatible cache entries require a native recheck.
Changed evidence and invalid required receipts block recovery. No auxiliary
modules are imported from the old run. The usual connection repair, final audit,
unconditional closure and verified delivery gates still apply.

The common model carrier retries positively identified temporary remote errors
(capacity, service availability, transient rate limiting or connection failures)
inside the same isolated thread. It retains actual drafts, source probes and
immutable tool receipts and uses the stage's existing short continuation input.
It does not repeat the initial task or execute a repeated completed tool-call ID
twice. The selected model, reasoning effort, speed, inputs and acceptance gates
remain fixed. A mathematical nonpass continues through normal located repair;
it is not a remote error. Authentication, billing/quota, unsupported settings,
context/output limits, cancellation and local/provenance faults are not remote
retries. An unclassified failure remains visible rather than guessed transient.

Retry waits are exactly 60seconds, with at most 30 retries after the original
failure. Carrier-level provider retries are disabled. Waiting requires no model
call and remains cancellable. Nonretryable faults, unknown/local bugs and retry
exhaustion enter `PAUSED_ERROR` and notify the owner with the local `codex queue`
command. Live recovery and decision checkpoints retain their resources. If the
case has already unwound without a live control path, its controller saves the
incident, releases owned temporary resources and exits. The case remains
paused. Inspect with `yui.py errors RUN`; resume a supported live checkpoint
with `yui.py resume-error RUN --incident ID`; cancel with `yui.py cancel RUN`.
The [error lifecycle](error-lifecycle.md) specifies categories, owner routing,
full diagnostic logs, control guards and the only authorized exit boundaries.
Original faults, qualifications and missing usage remain visible after recovery.
A qualified submission still needs the unchanged mathematical acceptance gates;
resumed work is never relabeled a fault-free or cold first-pass success.

For a run that already exited before this in-session recovery was available,
the invoking agent can continue explicitly selected interrupted NL0/Audit A work:

```sh
python3 -B /path/to/Yui/nl0/scripts/yui.py resume /paper/rigorous-proof/OLD_RUN --detach
```

This prepares a new owned run, checks that the old processes exited, and binds
the exact original inputs/profiles, actual last remote failure and selected old
evidence. The old run is preserved. `--prepare-only` inspects this boundary before
`execute`. A definitive release-ready NL0 is restored byte-for-byte; only exact
qualified complete Audit A scopes are inherited. Incomplete reviews get fresh
isolated contexts without prior judgments. An interrupted unreleased author
uses its original declared inputs, including an own draft only if that draft
was already an explicit input. This is a disclosed warm continuation, not a
resurrected carrier or a new cold attempt. Previous usage stays in the old run.
This entry supports authoring/Audit A recovery only and rejects unknown faults,
live old owners, changed inputs, completed workflows or unsupported later phases.
A former explicit deadline cannot be reset: a finite-budget old run without a
retained absolute deadline is rejected. New stages then use the common carrier's
in-session remote retry throughout the remaining workflow.

## Observe, stop and clean

The detached controller journals and sends status at the configured interval.
Use the compact, read-only observation command for an on-demand check:

```sh
python3 -B /path/to/Yui/nl0/scripts/yui.py observe /paper/rigorous-proof/RUN
```

This reports small metadata and exact process identities, without proof bodies
or new model/Lean calls. Full `status` remains available for located diagnosis.

```sh
python3 -B /path/to/Yui/nl0/scripts/yui.py status /paper/rigorous-proof/RUN
python3 -B /path/to/Yui/nl0/scripts/yui.py cancel /paper/rigorous-proof/RUN
python3 -B /path/to/Yui/nl0/scripts/yui.py cancel /paper/rigorous-proof/RUN --task T003
python3 -B /path/to/Yui/nl0/scripts/yui.py cleanup /paper/rigorous-proof/RUN
python3 -B /path/to/Yui/nl0/scripts/yui.py cleanup /paper/rigorous-proof/RUN --apply
```

Status writes coalesce to at most once per second, with a five-second liveness
heartbeat; both are program operations, not model calls. Usage updates on actual
provider reports, not every heartbeat. In-flight/missing usage remains unknown.
Cleanup previews by default, requires exact marked run roots, verifies process
PID/start identity/PGID and registered workspaces, and refuses deletion if exit
is unconfirmed. A selected-case stop/cleanup must not kill sibling cases or the
desktop application. Original problem files, installed skill and shared toolchain
are preserved. Cleanup can remove scientific results only when explicitly requested.

## Installation verification

Use `yui.py doctor` and `yui.py selftest`. Software tests and neutral controls are
inside this skill; no examples checkout, test/support directory, old results,
personal skills or chat memory are required. The current strong isolation backend
requires macOS sandbox-exec, a compatible configured carrier, Python,
ripgrep and the pinned Lean/Mathlib environment. Missing prerequisites fail
explicitly; no unrestricted execution fallback is silently used. Selftests use
neutral fixtures and controlled executors, not a new mathematical benchmark.

At invocation and on actual source deferrals, display the [source qualification notice](conditional-sources.md). A conditional completion is not an ordinary PASS.

## Frozen proof recovery after a native-cleanup fault

After verified software repair and explicit user authorization, use
`yui.py resume OLD_RUN --repair-native-cleanup --prepare-only`, inspect the new
job, then execute it with `--detach` or omit `--prepare-only` for direct dispatch.
This route requires the old controller and all owned processes to have exited,
an actual `PROOF_UNFINISHED` result, an unchanged accepted source and frozen
interface, and only positively identified native-process cleanup faults among
the unfinished proof jobs. It refuses live work, changed profiles/worker counts,
mathematical nonpasses and unrelated execution failures.

The continuation skips NL0, Audit A and interface authoring. Previously checked
local bodies are candidates for fresh native rechecking, not a fabricated full
proof receipt. The stopped worker's own hash-bound drafts, including an
unaccepted helper interrupted during cleanup, may be restored only in the exact
same local packet. Record the fresh worker session and all old costs. Assembly,
native trust inspection and bound semantic authority remain required; their
normal located-repair boundaries are unchanged.
