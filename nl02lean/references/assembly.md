# Postprocessing: connect checked nodes into the source-facing Lean proof

After every required local body is checked, automatic translation hands the
selected proof bundle to Audit B. Its export compiles the connected
`Translation.P` together with `AuditBExport.P` in a single module. A separate
kernel inspection checks the exported signatures and dependencies.
Invoke the serial **connection author** only for actual connection or
library-discharge repair. It retains its own
conversation and checked candidates, separate from pre-freeze review. Normal
final Audit B is machine-only and inherits that frozen semantic authority.
Only a proof-valid interface deviation opens an independent B-final review.

Complete-file fragment, assembly-input, export and Audit B inspection checks
start at thirty minutes. Each actual wall timeout receives a source-located
diagnosis. Workload-only findings allow 45 and then 60 minutes; no further
increase is permitted. Code defects return for repair at the current allowance.
Final b2lean closure uses the same separate whole-file policy. Local node and
helper checks retain their six-minute increments through thirty minutes.
Case/stage deadlines and shorter explicit check limits remain binding.

## Entry and immutable inputs

Require all planned proof bodies, exact interface/plan/source bindings and the
accepted NL0/Audit A authority. A missing producer or failed local job keeps
assembly blocked, even if all its consumers passed conditionally. Revalidate
the existing authority; do not rerun unchanged Audit A.

The author receives this problem's actual proof bundle, frozen contract/plan,
original H/E/M/N/P/D inventory, source-output map and own saved assembly
feedback. It may read its own checked proof bodies. Other cases, developer
history and hidden reference proofs remain unavailable. Do not preload all
background notes; retain their node-local reference locations.

## Connection rules

1. **Close the implementation DAG.** Use the frozen topological order and exact
   parameter/binder order. Supply each internal input with its actual checked
   producer; preserve implicit and instance arguments. Source-facing N outputs
   must use their recorded T realizations. Never replace a missing producer by
   an assumption, placeholder, opaque proof or changed target.
2. **Discharge retained M ports.** Supply a real Lean proof of each port in
   `library_terms`, preserving required H/E. Any proved result in the pinned
   Mathlib environment may be used; no matching source-M name, library signature
   copy or permission ledger is required. New interfaces should normally apply
   the library directly and omit unnecessary M ports. A declaration name alone
   cannot discharge an assumption.
3. **Export the original interface.** Retain all original H/E, parameters and
   definitions; remove M as assumptions by supplying the library proofs. Do
   not change representations, domains or hypotheses to force a match. The
   generator inspects the conditional theorem's actual universe parameters.
   Those occurring in retained parameters/H/E/conclusion are inferred from
   that interface. Only implementation-only levels absent from the retained
   interface are instantiated at zero at this application site; the general
   library declarations stay intact. Elaborate the generated assembled root
   synchronously (`set_option Elab.async false in`) so proof-only universe
   parameters are included at declaration commit. This does not serialize
   separate proof workers. Compile the
   result; do not guess that implicit inference succeeded.
4. **Build a standalone artifact.** `Proof.lean` contains definitions, actual
   local proofs, connected conditional root, checked library discharges and
   final `AuditBExport.P`. It is compiled before audit instrumentation is
   appended. `assembly.json` and `assembly-compiler.json` record that real
   complete-file outcome. A conditional fragment is not this gate.
5. **Prepare actual audit evidence.** After standalone assembly passes, inspect
   actual E/P kernel signatures and root closure. Carry short author
   correspondence notes for every E and complete P; relevant definitions and
   hidden fields remain visible to the independent reviewer. Save `Audit.lean`, `compiler.json`, `inspection.json`,
   correspondence, source/proof hashes and the review packet. Inspection uses the configured single-native-call limit and Lean heartbeat policy. An explicitly requested cutoff or
   actual execution failure is an incomplete inspection, not a mathematical
   rejection. Full endpoint fidelity and kernel trust checks still apply.

## Repair and handoff

The automatic route saves `GRAPH_ASSEMBLY_PENDING` with `assembly: null`.
Use the Audit B records for the actual export outcome. Standalone
`run_graph.py` and `workflow.py run` retain the fragment check and record
`FRAGMENT_ASSEMBLED` or `GRAPH_ASSEMBLY_REPAIR_REQUIRED` according to its
result. Keep the original round and any compiler feedback unchanged.
All three states allow selection and preparation of the bound proof bundle.
Final acceptance still requires a checked export and independent inspection.
Partial `GRAPH_REPAIR_REQUIRED` / `GRAPH_UNFINISHED` rounds stay with local
diagnosis or recovery.

For an export failure, inspect `assembly-compiler.json` and the actual module
input bound by `compiled-module.json`. The controller does not automatically
retry the fragment. To isolate the conditional graph, use `ir.py check` with
the selected round's `inputs/contract.json`, `inputs/plan.json` and
`--proofs proofs.json`.

Use `check_draft` for actual feedback and keep the saved candidate. The result
identifies the candidate and failing layer; compiler errors precede long
printed types. `read_assembly_feedback` reads only this author's candidate,
generated Lean, full compiler output or mechanical records in bounded pages.
Follow pagination when a short excerpt is insufficient. Correct legitimate
mapping/library-application/connection errors without restarting proof authors.
For library applications or representation conversions, follow the same
[Lean implementation safeguards](lean-writing.md) used during local proof work.
Submitting the identical checked candidate reuses its exact hash-checked native
result; this does not create a semantic review or a new PASS.

The optional `proof_patches` object maps existing T IDs to replacement internal
tactic bodies. It cannot create a missing node or change contract/plan/E/P or
meaning-determining definitions. Native-check the complete patched proof bundle.
Internal auxiliary lemmas may be proved inside those bodies; no new premise is
allowed. Ordinary local body defects return to their owning authors; global
proof connection is this author's responsibility.

An actual frozen-interface or source-premise defect pauses for the user; no
automatic unfreeze/rewrite is authorized. A generator/tool defect is execution engineering; report the concrete
diagnostic and preserve the draft if it is outside the author's allowed edits.
Do not report a source paper unavailable merely because a short log was cut,
or call an unlocated name-format rejection a mathematical gap. No routine
progress essay or periodic model continuation is required.

Hand off only after **standalone assembly and mechanical inspection pass**.
The machine validates frozen full E/P, relevant definitions and complete proof
closure under [Audit B](audit-b.md). A proof-valid contract deviation instead
requires actual B-final semantic review and warning-qualified delivery. It receives
no author's suggested verdict; it cannot override invalid proof evidence.
`ASSEMBLY-PASSED`, `AUDIT-B-MECHANICAL-PASSED` and a structurally accepted mapping
are distinct from the actual final Audit B PASS.
