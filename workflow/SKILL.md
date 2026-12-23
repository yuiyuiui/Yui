---
name: yui-workflow
description: Route frozen Yui proof requests through natural-language review, conditional Lean formalization, or explicit checked foundation discharge.
---

# Yui public workflow

Give the Yui operator a proof, its complete target and one of three goals. Use `nl0/scripts/yui.py run` from the parent Yui installation. The `audit` entry ends after independent natural-language Audit A. The `conditional` entry continues to checked Lean assembly and Audit B. The `unconditional` entry additionally prepares the foundation registry before local authoring and checks actual discharge at the end. A residual theorem requires an explicit user decision. Each exit in [the definition](workflow.json) identifies the scope actually achieved.

The unconditional entry freezes the reviewed foundations and supplies a structured route seed. Both routes select a provisional NL0 outline. The local author writes its proofs. A located defect in the outside assignment goes back to the NL0 global author, who can publish a replacement under the same foundations. Independent Audit A reviews the complete written graph. By default the workflow seals that accepted graph for delivery or Lean translation. The native case adapter invokes the mathematical workers and checkers in the pinned Yui runtime. Their prompts, native check policies, compatible cached libraries and recovery histories remain with those workers.

Before any new foundation proof bodies, the basis author saves and selects the
complete natural-language source-to-target route using the existing preparation
tool. Private proof diagnoses return located defects to that owner while retaining
independent checked work. Reviewers may save actual subjudgments in their own
review; these neither complete a parent item nor become a new independent review.

Before the final foundation freeze, the existing native inspection checks that
each native M names one imported theorem with the whole registered type. A
bundle or adaptation uses its checked prepared E instead. The existing basis
review explicitly covers classification, source support, actual types, consumers
and these exact downstream references. NL0 inherits native source metadata from
the reviewed package; neither a new probe nor model retyping is required.
Unchanged successful compilation can survive metadata-only repairs. Changed
source, type, checks, tools or environment must pass their native checks again.

Stable proof compilation uses case-owned modules with exact source/environment
bindings. Small wrappers still inspect all project dependencies and axioms,
including imported generated modules. Unsafe scope replay falls back to full
source checking. Delivered source rebuilds without the cache. One complete native
inspection artifact is retained; compiler records reference its exact bytes.

The local author can read the assigned scope with `read_author_packet` before
writing the proof. `check_draft` saves local body batches and checks the whole
proof when they are complete. In full Lean runs, the optional refinement
steps in `nl0-format.md` apply only when the frozen `lean.refine_audited_graph`
is `true`. After Audit A, the author can then extract private nodes inside
flagged blocks and inspect both ends of each new interface. The original
assignment stays current until Audit A covers the revision, with unchanged
eligible reviews reused. `report_graph_issue` hands back a batch of outside
blockers with saved compatible bodies. A true mathematical obstacle keeps its
own outcome. A protected foundation defect uses `report_basis_defect`.
Independent Audit A reviews the completed proof in its selected context. An
identical rejected graph pauses immediately. The definition bounds global
repair rounds. A first-pass request records its first nonpass.

For a basis entry the global author receives a numbered graph. Each directly used foundation has one working M/E label, shared by all its consumers. Graph repairs can rename that label by B identity before the Audit A seal. The Lean translator and final exporter use the same selected revision. An author cites a staged document by its declared input ID. The receiving validator binds the actual local bytes.

## Operators

For a new proof project, select `--carrier codex`, `--carrier agy` or
`--carrier opencode` on `init-config PROJECT`, `prepare` or `run`. Match the
invoking client unless directed otherwise. Settings live in `.yui/yui-config.json`.
Existing root-level configurations remain valid. Each case freezes its
effective settings in `runtime/yui-config.json`. Resume uses the bound carrier.
Codex can deliver progress to the owner thread. For ACP clients use
`observe RUN` and `errors RUN` to read local status.

Foundation planning and Lean authoring expose the optional `consult_strategy`
tool. Omit `ids` to read a short catalog, then select any relevant IDs for
complete guidance. The query and reply contracts live in the same workflow
definition as the case. A zero-lookup run has the same proof and review gates.

The Yui case owns the process group, budget, material requests, decisions, checkpoints, delivery and cleanup. Read `yui.py status RUN`, `observe RUN` or `errors RUN` for the live owner and exact incident. Supply source bytes with `supply-material RUN --incident ID --file FILE`. Use `resume-checkpoint RUN --id ID` at a requested stage boundary. When a user says they sent the requested reference, inspect attachments actually received in the owning chat. Bind the matching file to the open incident. If there are several plausible editions, ask which one to bind. Leave the request waiting while no matching file is available. `verify-delivery RUN/delivery` rechecks the portable graph, evidence and endpoint inventory. Supply `--comparator BINARY` to build and compare the theorem package. `cleanup RUN --apply` explicitly releases owned scratch and preserves the verified delivery.

Each `observe` case includes a `progress` record with the latest frozen plan,
the local passes recorded in that round and their trailing ten-minute count at
`updated_at_utc`. It reports current activities, the latest complete-target
check, the latest collected helper result, and the longest observed blocker.
Report `observation_gap` when present. Use the terminal and process-exit
fields to authorize cleanup.

OS process queries use fresh 5/15/30-second attempts. If native shutdown still
cannot be confirmed, the caller preserves its live handle and checkpoint and
requests diagnosis from the owning AI. Read the supplied process-recovery entry;
diagnostic dispatch requests owner resume and confirms takeover only after a
fresh bound diagnostic observation. Missing acknowledgement is recorded and
escalated once after sixty seconds; queue success alone grants no takeover.
`process-diagnose RUN --incident ID` collects bounded observations and
`process-decision RUN --incident ID --report FILE` submits located owner advice.
Only fresh identity/group checks release the suspended operation. A delayed
recheck is scheduled once; further retries require owner investigation. Unknown
causes stay unknown, advice never grants proof acceptance, and ordinary explicit
cancellation remains available. The owner prepares/tests authorized operational
repairs before escalating concrete choices to the desktop user; it never hot-edits
the frozen runtime or restarts unaffected proof work.

The standalone protocol CLI accepts a prepared job binding in `{"job":{"path":"…/job.json","sha256":"…"}}`. Run `python scripts/flow.py start PROTOCOL_DIR ENTRY @input.json` from this package with a fresh protocol directory, separate from the case. This runs the frozen case or reads its corresponding completed transitions. Use Yui controls against the case path for operational interaction.

## Maintenance

The private [proof-round policy](blocks/proof_rounds.py) owns graph outcomes and
retained-round reading. The automatic translation route records
`GRAPH_ASSEMBLY_PENDING` when all local bodies are checked. Audit B compiles
the connected proof as part of the export and then inspects the kernel evidence.
Standalone graph runs still record `FRAGMENT_ASSEMBLED` on success or
`GRAPH_ASSEMBLY_REPAIR_REQUIRED` on failure. All three complete rounds can
supply bound inputs for assembly. Only `FRAGMENT_ASSEMBLED` records a passed
fragment check. Keep the selected report unchanged through export and repair.
`GRAPH_REPAIR_REQUIRED` and `GRAPH_UNFINISHED` expose only partial work for
diagnosis or individually bound reuse. With no explicit selection the reader
returns the default location, including before a report exists; each consumer
still applies its own readiness gate. Final acceptance always checks actual
standalone compilation, kernel closure and the semantic authority. Portable
reader/state cases are registered in [checks.json](checks.json); the parent
repository also tests the actual frozen-interface handoff and native repair.

Before the NL0 local author closes its submission, check its actual Audit A
handoff against the receiving port with `ctx.check_output`. Return a rejection
to the active author for repair.

The private [Lean handoff contract](blocks/private_proof_handoff.py) owns the
versioned manifests within `translate`. Each local author receives one JSON
request with four relative file references for its goal, direct inputs, source
and review. The independent interface reviewer sees those same node inputs
before freeze. Private auxiliary work uses a request and an independent result
manifest for each helper. A parent can collect any ready result, or checkpoint
its turn and yield the shared proof slot while it waits. The registered checks
cover scoped file bindings, wrong-task rejection and conditional result fields.

The private [native recovery policy](blocks/native_recovery.py) supplies bounded
same-owner progress after a failed native request, including direct children and
exact returned-call references. Its read tool pages existing results; it neither
dispatches replacement work nor decides mathematical acceptance. Identical
disconnects reuse the same small index, and revised role inputs start a fresh
index. Independent cases in [checks.json](checks.json) cover scope, pending and
failed work, uncertain delivery, paging and input provenance. The parent tests
also inject a failure while a tool is serving its children and exercise result
retrieval through the real native Codex/Code Mode client with a local fake provider.

Install [requirements](requirements.txt) in the local Yui Python environment. Use `python scripts/flow.py check`, `plan`, `diagram` and `test` to inspect the same definition the cases execute. Edit a consumer contract at its owner, version incompatible changes, and add an independent expectation to [acceptance.json](acceptance.json) before regenerating path tests. Audit the package with the registered workflow-builder before and after a change. Run the parent Yui regression suite, including native CLI and Lean tests, before recording a new maintenance baseline. The protocol fixtures exercise every declared route using offline adapters. Real proof acceptance comes from the corresponding native reviews, Lean checks and actual output.
