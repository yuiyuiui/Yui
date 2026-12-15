# Fault treatment, retained pause, and authorized exit

Classification describes what failed. Treatment decides whether to retry or
wait for an operator. A case with a saved pause can release its execution
resources while remaining incomplete. The local Python controllers own these
transitions even when the network and model service are unavailable.

| Fault | Category | Automatic treatment |
| --- | --- | --- |
| HTTP 401/403 or model/account authorization | `model_auth` | Pause immediately |
| HTTP 402 or depleted credit balance | `model_balance` | Pause immediately |
| Explicit exhausted usage/quota, including quota-related 429 | `model_quota` | Pause immediately |
| Transient 429/503 or recognized server overload | `model_capacity` | Retry at60-second intervals, at most 30 times |
| Recognized remote connection failure | `model_transport` | Same bounded retries |
| Remote request timeout | `model_timeout` | Same bounded retries |
| Interrupted response stream | `model_stream_interrupted` | Same bounded retries |
| HTTP 400/404/413/422, unsupported request/context/output settings | `model_request_rejected` | Pause immediately |
| Unrecognized native service error | `model_unknown` | Pause immediately; preserve the original native event |
| Local controller/tool/provenance fault | `harness_bug` | Pause immediately; require verified repair |
| A remaining mathematical/source obstacle, qualified first-pass interface nonpass, or explicit whole-case budget stop | `workflow_blocked` | Retain the original outcome and wait for an authorized action; no remote retry or implied software fault |

Explicit quota/auth/rejection evidence takes priority over a generic capacity
code. A mathematical nonpass is ordinary located repair, never a remote retry.
Native Lean checks have [separate wall limits](../../nl02lean/references/execution-protocol.md#lean-check-limits).
Ordinary checks default to twenty minutes and whole-file checks to thirty.
A compiler timeout preserves the diagnostic and does not trigger service retries.

## OS process queries and live native recovery

Process snapshots use fresh 5/15/30-second attempts. Native identity/cleanup
uncertainty retains the child handle, compiler result and exact source before
requesting the existing owner AI's diagnosis. The actionable owner notification
replaces the ordinary no-response-required alert for this operational checkpoint.
Use the [process recovery entry](process-recovery.md) for bounded observations,
bound advice, one delayed recheck and escalation to concrete desktop choices.
Only the caller's fresh identity/group checks resolve the wait; incomplete or
timed-out compilation stays a nonpass, and remaining trust checks still run.
This does not authorize cancelling/restarting independent work, hot-editing the
frozen runtime, signalling unknown processes or changing mathematical premises.

## Explicit whole-case budget

Whole-case and stage totals remain unlimited by default. An explicitly selected
whole-case deadline is shared across authoring, Audit A, translation, queues,
native checks and service retry waits. On expiry, workers stop new work, request
the bounded interruption of any current native generation, save their actual
results and release execution slots before the case controller saves the pause
and releases its temporary resources.
Already-completed tool results may be redelivered by exact call ID, but new late
tool calls are not executed while interruption is being confirmed.

The retained case stop is `CASE_DEADLINE` under `workflow_blocked`. Qualified
fault-free evidence supports `MODEL_BUDGET_EXHAUSTED`; recorded execution faults
instead give `UNFINISHED_WITH_EXECUTION_FAULT`, and missing identity/health gives
`UNFINISHED_ATTRIBUTION_UNVERIFIED`. Original faults and bound stage results
remain available. Each role revision keeps its health evidence independently
of usage accounting; a later healthy revision does not erase an earlier fault.
An authorized translation reset archives health metadata and costs before
removing translation artifacts. Archived judgments do not become new acceptance.

Ordinary `resume-error` cannot extend an exhausted frozen budget. A continuation
requires explicit budget authorization and a supported checkpoint. Explicit
cancellation takes precedence when cancellation and expiry are observed together.
An already-authorized delivery can finish recording its existing result after
time spent awaiting the user; new review/reset work still checks the budget.

## Retry and pause

The original failed attempt is followed by at most 30 additional attempts, each
after 60seconds, in the exact same isolated carrier/thread with the same profile,
drafts and tool receipts. Native provider retries are disabled so they cannot
multiply the controller's limit. The counter covers failed native work requests;
a successful matching native work completion resets the current incident. The
native client may perform many model/tool exchanges inside one work request;
Yui does not invent per-HTTP success/reset observations. Lifetime retry totals
remain cumulative and explicit manual resume starts a new bounded incident.
Faults, elapsed time, checkpoints and known usage remain retained.

Before the next turn after a failed native request, the shared carrier supplies
a bounded structured progress index. This applies to every role, including a
worker that dispatched its own workers. It contains actual same-owner call and
return identities, small draft counters, and direct child states from the
existing task recorder. Heartbeats and elapsed time do not trigger reconstruction;
an empty index leaves the ordinary continuation unchanged.

`read_recovery_state` reads that owner's exact arguments or returned JSON by
call ID and content hash, with pages of at most 12000 characters. The reminder
shows at most 16 calls and 16 direct children; its index reader also pages older
entries. Full returns remain in the existing tool history and tool log. Identical
reconnects reuse one small immutable progress record. A result flushed to carrier
stdin remains available even when model receipt is uncertain. The owner LLM
decides whether it needs to read a return, wait, continue or repair locally.
Recovery itself starts no model/Lean work and never cancels or repeats a child.
Saved progress and returned proposals do not grant mathematical acceptance.
The native input audit binds each reminder to its same-thread calls and actual
tool returns. A revised role starts a new progress index under its current inputs.

A successful submission is saved before requesting native interruption. The
matching native completion confirms the handoff. An unexpected native stdout
EOF, invalid JSON, foreign thread/turn/tool or local evidence failure pauses as
an actual local fault; a controller-requested interrupted work completion is
not a network error. No Python HTTP headers, sockets or response tails are
involved in this decision.

Nonretryable faults and exhausted retries enter `PAUSED_ERROR`. A live gate
waits without model calls or automatic phase replay and retains its resources.
An unwound case with no live control path stores a bound pause instead and
releases its batch slot. Successfully submitted roles wait for their specified
handoff: global PASS,
all-local PASS, accepted interface freeze or final delivery. Save the outputs and
bound reviews before closing those roles. A draft submission alone is not a
closing boundary; its own conversation remains reusable during revisions.

Each pause saves `error-state.json` and a per-incident record under the affected
stage's `error-incidents/`. These include category, HTTP/code evidence, original
diagnostics/traceback with credentials redacted, retry count, process identity,
checkpoint and exact control commands. Original transport/tool logs remain
available. A local pending notification stays recorded if the front end cannot
be reached.

## Offline front-end report

Dispatch captures the owner task from `YUI_OWNER_THREAD_ID`, or `CODEX_THREAD_ID`
in a Codex task, in owner-only `owner-context.json`. This identity is never part
of mathematical model input. Outside Codex, explicitly set `YUI_OWNER_THREAD_ID`
to a real receiving task if desktop delivery is wanted.

Python calls the installed local `codex queue --thread ID --message TEXT` with
fixed diagnostic text. It requires a compatible local CLI and the desktop task
to exist. Notification generation itself needs neither internet nor an LLM.
The script uses `YUI_CODEX_BINARY`/normal runtime discovery, never a developer's
absolute home path. Failed delivery stays `PENDING` in the local outbox for up
to three attempts 60 seconds apart. The owner heartbeat also reports pending
error metadata and must not mark a pause terminal.

Only native HTTP 403 connection failures and `modelNotFound` can share an
alert. The run binding, owner thread, full model profile, structured error and
redacted payload must match. Only the trailing `cf-ray` request ID is ignored.
Wrapped, mixed and other faults retain individual alerts.

The first `QUEUED` receipt starts a fixed 300-second window under
`RUN/logs/model-alerts/`. While a send is in progress, peers defer to their
next outbox check without consuming an attempt. Matching pauses record
`SUPPRESSED` and the first incident ID. A new incident alerts again after
expiry, after any member actually reaches `RESUMED`, or when the window
cannot be verified. Existing suppressed pauses never requeue on expiry.
Use `yui.py errors RUN` to list every pause. Each keeps its own diagnostic,
execution history and recovery command.

## Inspect, resume, cancel

```sh
python3 -B nl0/scripts/yui.py errors /absolute/path/to/RUN
python3 -B nl0/scripts/yui.py resume-error /absolute/path/to/RUN --incident INCIDENT_ID
python3 -B nl0/scripts/yui.py cancel /absolute/path/to/RUN
```

Fix the reported account/network/request issue before explicit resume. Resume
is bound to one current incident and the exact live owner PID/start/PGID; it
continues the same thread and never starts a replacement attempt. Restored
credentials may refresh only the same account; changing model/account identity
is not an implicit recovery. Completed tool-call IDs retain their original
results and cannot execute their side effects twice.

Unknown/local software faults and ambiguous protocol checkpoints stay paused
when a safe replay boundary is unavailable. `resume-error` refuses those cases;
the operator must inspect/verify the repair and select a supported checkpoint.
An installation edit does not silently change a running job's frozen runtime.
The guarded `resume` commands apply only to exited current-format attempts;
never use them instead of a live error pause.

## Exit and cleanup

Resource termination/deletion is authorized only by:

1. A specified successful role boundary: close the global author/reviewer after
   global acceptance, local pairs after all-local acceptance, preprocessing roles
   after accepted interface freeze, and remaining roles after finalized delivery.
   Save bound handoffs first. Normal final Audit B is machine validation inheriting
   the independently reviewed interface; faithful drift requires B-final and a warning.
2. An explicit user cancellation, including a user-requested `cleanup --apply`.
3. An explicit B-final choice through `final-decision RUN --incident ID --action
   deliver-actual|recheck|reset-translation`. No default choice exists. Different
   result delivery is not completion of the original target. Recheck creates only
   the requested new review. Reset releases only translation resources, deletes
   translation outputs/native files, retains original NL0/A and cost ledgers, then
   reruns translation. A stale incident, changed owner or unconfirmed cleanup
   blocks the action. Earlier failures are never relabeled PASS.
4. An unwound case owner with a bound pause and no live control path. It
   releases only owned execution resources. The original failure, saved work,
   and diagnostics remain available for an explicit next action.

Early B-final blocking retains incomplete coverage and actual findings. Explicit
`deliver-actual` binds the existing findings report, user decision and compiled
proof as `USER_DELIVERY_EVIDENCE`; it does not synthesize a complete `review.json`.
The case's audit summary records these under `delivery`, while normal completed
audits retain their `review` receipt. The batch controller recognizes
`DIFFERENT_RESULT_DELIVERED` as an authorized end, with the original target still
uncompleted and `all_cases_accepted` false for that result. Before acting on any
of the three decisions, the controller rechecks the exact findings-report and
final-proof bindings captured before the user wait. Changed or missing evidence
blocks the action.

Faults, retry exhaustion, a stage directory, a model's normal reply, a submitted
draft, elapsed time or a child-process exit cannot grant this authorization.
Parent controllers retain and report an abnormal child exit instead of declaring
the task finished. Existing scientific outputs and error evidence are retained;
automatic successful finalization removes only owned ephemeral resources.
Deleting an entire selected scientific run remains an explicit cleanup action.

Process cleanup reaps the registered parent and checks its private group's live
members, including members that survive the leader. Signals require matching
PID/start/PGID identities; a known surviving member may anchor the group's
ownership after leader exit. An unknown orphan group or failed OS query keeps
cleanup unconfirmed and preserves resources. Positive evidence of a new group
leader with a different start identity excludes a numerically reused foreign
group. Parent exit alone cannot yield `CONFIRMED_NO_OWNED_PROCESSES`.

Stage resource retention and authorized release are separate owner receipts, so
deferred cleanup does not rewrite hash-bound judgments/results. The existing
source, target, independent-review, interface, kernel and A/B validators remain
mandatory; an operational resume never grants mathematical acceptance or
fault-free benchmark timing.

## Native error source

New runs consume Codex error/failed-turn notifications. Python never forwards
HTTP or inserts error headers into a response stream. Native request and stream
retry counts are configured to zero; the explicit 60-second/30-retry policy
applies to failed native work requests in the same role thread. Native events
are retained, including any reported internal retry. Exact native compatibility
messages for `other` stream disconnect/idle-timeout errors are recognized only
at this error boundary; arbitrary mathematical/tool prose is never scanned for
HTTP codes. Unrecognized native failures pause with `model_unknown`.

An explicit resume sends the next work request to the retained Codex thread directly.
A further disconnect follows the ordinary request error and retry path.
Post-submission native interruption is an expected handoff after durable save,
not a remote fault or authorization to close the role. Unexpected native stdout
EOF, invalid messages or local I/O errors remain actual execution faults.

A Code Mode helper spawn failure can arrive as a native `exec` tool result,
rather than a top-level error. The controller matches the completed native
call/result identity and latches this as `harness_bug`. It requests interruption
of that role's current generation once, records whether native completion was
confirmed, and waits in retained `PAUSED_ERROR`. A normal later turn completion
does not erase the fault or authorize another “continue”. Model-written prose
and ordinary rejected candidates are not scanned for this error. Missing or
changed bound native components fail verification before new role dispatch.
