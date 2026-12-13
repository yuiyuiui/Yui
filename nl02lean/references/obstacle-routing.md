# Indexed obstacle diagnosis and strategy retrieval

An author may call `consult_strategy` at any point, including before the
first Lean check. `{"bank":"lean"}` returns a short catalog. The author
can select by meaning in their own language and request, for example,
`{"bank":"lean","ids":["ST012"]}`. An empty selection is valid. Each read
returns up to three whole cards and 16 KiB of card text; `omitted` identifies
selections exceeding the byte limit. Preconditions remain to be checked in
the current task. Submitting without any lookup requires no acknowledgement.

Foundation planning and frontier authors can request the
[foundation catalog](../../nl0/basis-bank/README.md). Lean interface authors
can consult either catalog. Lean proof authors (including private foundation
proof workers) and the Yui connection author can consult the Lean catalog
only. Independent diagnostic roles, reviewers and the direct control arm
have no catalog access. New cases freeze the optional catalogs, cards
and evidence separately from the executable snapshot. The role's tool log
records each actual read.

## Automatic native resource feedback

Normal Yui interface authors and proof queues freeze ST020 and its source,
index and evidence at entry. A failed interface type probe, interface candidate
check or submission, main-proof check, or auxiliary check receives
`repair_advice` in the same tool result when Lean reports a native wall timeout
or heartbeat exhaustion. Local ST020 lookup makes no model call. The author
uses the compiler output to choose a repair. After a native wall timeout,
follow the [repeat check rules](execution-protocol.md#lean-check-limits).
An explicit `report_proof_obstruction` request follows the separate
[proof diagnosis route](proof-repair.md#local-proof-work).

This does not enable arbitrary `find_strategies` queries. Successes, ordinary
type errors, cancellation, provider faults, native cleanup faults and direct-arm
work do not trigger this delivery. A missing, modified or version-inapplicable
card yields explicit unavailable-advice metadata while preserving the native
failure and ordinary local repair. Advice never changes acceptance or adds a
premise. Retained tool logs and stage manifests identify the policy and card.

Checked shared theorem lookup is a separate mechanism described in
[shared-lemmas.md](shared-lemmas.md). It does not query these advice cards.

## Tagged strategy query for standalone queues

First identify the failed local transition from its goal, exact context,
compiler diagnostic and attempted application. If the local audited-note index
already addresses the missing premise or transport, follow the
[local note procedure](translation-rules.md#use-local-audit-a-notes-when-they-can-shorten-an-implementation-route).
Do not infer a mathematical gap from elapsed time or one compiler error.

A compact query describes the implementation family and observed obstacle:

```json
{
  "family": "representation",
  "tags": ["conversion", "congruence"],
  "facts": ["source_relation"],
  "contraindications": []
}
```

Families are `representation`, `analysis`, `calculation`, `interface`,
`provenance`, `execution`, or `unknown`. Select a family from the actual failed
operation; abstain when the diagnosis is unclear. The helper does not guess a
strategy from mathematical keywords, specific library names or formula tokens.
It only recognizes explicit execution-fault flags. A transport failure is not
a mathematical rejection.

At the tool boundary, `grounded_query` supplies the exact pinned version from
the immutable contract and preserves the reported classification when no
execution fault is supplied. It records both inputs to the routing decision.
Neither reported prerequisites nor the selected family are independently
verified by this step.

## Bounded retrieval and evidence

The index contains family/tag postings and card metadata. Retrieval scores at
most 64 candidates and reads at most three cards. It reports truncation and
the number scored and read. The source/index, selected card and evidence hashes
must match. Retrieval can miss a useful strategy; no completeness is claimed.

Run from the Yui repository root:

```sh
python3 -B nl02lean/scripts/strategy_bank.py query --json \
  '{"family":"representation","tags":["conversion","congruence"],"facts":[]}'
```

`PRECONDITIONS_REPORTED` means that the query lists every prerequisite; it does
not mean those prerequisites are proved. `CONDITIONAL` lists missing ones.
Check them in the current proof context before applying the advice. Reported
contraindications can exclude a search recommendation; explicit ID lookup can
still read that card. Current Lean/Mathlib versions never exclude a reference.
Every card records paired source versions in `reference_environments`; these
describe historical context, not verified compatibility. Adapt and check any
suggested implementation under the current selected environment.

Cards use neutral examples and qualified evidence summaries. They contain no
historical proof excerpts, node identifiers or reference answers. Current cards
are `GENERAL_GUIDANCE`, not inherited successful runs. See
[the maintenance rule](../bank/rule.md) before optionally extracting a strategy
after a workflow. Keep detailed original provenance in the work records outside
the live bank and never feed evaluations back to a measured proof session.
