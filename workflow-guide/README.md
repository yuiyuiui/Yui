<a id="guide"></a>

# Yui workflow

Turn an existing mathematical proof into an independently audited NL0 graph or a verified Lean proof.

[Overview](#overview) · [Functional areas](#areas) · [Run controls](#controls) · [Technical reference](#reference)

<a id="overview"></a>

## Overview

![Overview. 22 nodes and 24 connections.](figures/overview.svg)

The audit entry accepts Request@1 and starts at request-audit.

The conditional entry accepts Request@1 and starts at request-conditional.

The continue-graph entry accepts GraphRepair@1 and starts at continue-graph.

The unconditional entry accepts Request@1 and starts at request-unconditional.

The audited exit delivers Delivery@1 through publish.audited.

The conditional exit delivers Delivery@1 through publish.conditional.

The different exit delivers Delivery@1 through publish.different.

The qualified exit delivers Delivery@1 through publish.qualified.

The qualified-audit exit delivers Delivery@1 through publish.qualified-audit.

The stopped exit delivers Delivery@1 through publish.stopped.

The unconditional exit delivers Delivery@1 through publish.unconditional.

[basis](#block-basis) · [basis-outline](#block-basis-outline) · [close](#block-close) · [continue-graph](#block-revise-graph) · [exit-audited](#block-exit-audited) · [exit-conditional](#block-exit-conditional) · [exit-different](#block-exit-different) · [exit-qualified](#block-exit-qualified) · [exit-qualified-audit](#block-exit-qualified-audit) · [exit-stopped](#block-exit-stopped) · [exit-unconditional](#block-exit-unconditional) · [nl0-local](#block-nl0-local) · [outline](#block-outline) · [publish](#block-publish) · [request-audit](#block-request-audit) · [request-conditional](#block-request-conditional) · [request-unconditional](#block-request-unconditional) · [translate](#block-translate)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| audit | → | request-audit |
| conditional | → | request-conditional |
| continue-graph | → | continue-graph |
| unconditional | → | request-unconditional |
| basis | frozen | basis-outline |
| basis | stopped | publish |
| basis-outline | selected | nl0-local |
| close | finish | publish |
| continue-graph | selected | nl0-local |
| nl0-local | finish | publish |
| nl0-local | formalize | translate |
| outline | selected | nl0-local |
| publish | audited | exit-audited |
| publish | conditional | exit-conditional |
| publish | different | exit-different |
| publish | qualified | exit-qualified |
| publish | qualified-audit | exit-qualified-audit |
| publish | stopped | exit-stopped |
| publish | unconditional | exit-unconditional |
| request-audit | selected | outline |
| request-conditional | selected | outline |
| request-unconditional | selected | basis |
| translate | discharge | close |
| translate | finish | publish |

</details>

<a id="areas"></a>

## Functional areas

[request-audit](#block-request-audit) · [request-conditional](#block-request-conditional) · [revise-graph](#block-revise-graph) · [request-unconditional](#block-request-unconditional) · [outline](#block-outline) · [nl0-local](#block-nl0-local) · [Inside nl0-local](#flow-nl0-local) · [detail](#block-detail) · [audit](#block-audit) · [await-revision](#block-await-revision) · [seal-audit](#block-seal-audit) · [audit-exit](#block-audit-exit) · [basis](#block-basis) · [Inside basis](#flow-basis) · [reduce](#block-reduce) · [freeze-basis](#block-freeze-basis) · [publish](#block-publish) · [translate](#block-translate) · [basis-outline](#block-basis-outline) · [exit-audited](#block-exit-audited) · [exit-conditional](#block-exit-conditional) · [exit-different](#block-exit-different) · [exit-qualified](#block-exit-qualified) · [exit-qualified-audit](#block-exit-qualified-audit) · [exit-stopped](#block-exit-stopped) · [exit-unconditional](#block-exit-unconditional) · [close](#block-close)

<a id="block-request-audit"></a>

### request-audit

![request-audit. 3 nodes and 2 connections.](figures/block-request-audit.svg)

The python adapter request\_audit receives Request@1 and returns a named port and its payload.

The declared effect is pure. Interrupted work can be attempted again.

[request\_audit implementation](#handler-request_audit)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Request@1 | → | request\_audit |
| request\_audit | selected | Job@1 |

</details>

<a id="block-request-conditional"></a>

### request-conditional

![request-conditional. 3 nodes and 2 connections.](figures/block-request-conditional.svg)

The python adapter request\_conditional receives Request@1 and returns a named port and its payload.

The declared effect is pure. Interrupted work can be attempted again.

[request\_conditional implementation](#handler-request_conditional)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Request@1 | → | request\_conditional |
| request\_conditional | selected | Job@1 |

</details>

<a id="block-revise-graph"></a>

### revise-graph

![revise-graph. 3 nodes and 2 connections.](figures/block-revise-graph.svg)

The model adapter revise\_graph receives GraphRepair@1 and returns a named port and its payload.

An uncertain external effect requires a receipt for the same operation before the run continues.

Give the located finding to the global author. Validate revised labels and every consumer against the same frozen foundations.

[revise\_graph implementation](#handler-revise_graph)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| GraphRepair@1 | → | revise\_graph |
| revise\_graph | selected | WorkingGraph@2 |

</details>

<a id="block-request-unconditional"></a>

### request-unconditional

![request-unconditional. 3 nodes and 2 connections.](figures/block-request-unconditional.svg)

The python adapter request\_unconditional receives Request@1 and returns a named port and its payload.

The declared effect is pure. Interrupted work can be attempted again.

[request\_unconditional implementation](#handler-request_unconditional)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Request@1 | → | request\_unconditional |
| request\_unconditional | selected | Job@1 |

</details>

<a id="block-outline"></a>

### outline

![outline. 3 nodes and 2 connections.](figures/block-outline.svg)

The model adapter direct\_outline receives Job@1 and returns a named port and its payload.

An uncertain external effect requires a receipt for the same operation before the run continues.

Select a working graph with each proposition's direct consumers and document locations.

[direct\_outline implementation](#handler-direct_outline)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Job@1 | → | direct\_outline |
| direct\_outline | selected | WorkingGraph@2 |

</details>

<a id="block-nl0-local"></a>

### nl0-local

![nl0-local. 4 nodes and 3 connections.](figures/block-nl0-local.svg)

The start entry of nl0-local receives WorkingGraph@2. Its named returns select the caller's output port.

[Open the internal flow](#flow-nl0-local)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| WorkingGraph@2 | → | nl0-local |
| nl0-local | finish | Outcome@1 |
| nl0-local | formalize | Audited@2 |

</details>

<a id="flow-nl0-local"></a>

### Inside nl0-local

![Inside nl0-local. 11 nodes and 12 connections.](figures/flow-nl0-local.svg)

The start entry accepts WorkingGraph@2 and starts at detail.

Called at nl0-local. Each ^port returns to the matching outcome of its caller.

[audit](#block-audit) · [audit-exit](#block-audit-exit) · [await-audit-revision](#block-await-revision) · [await-local-revision](#block-await-revision) · [detail](#block-detail) · [revise-audit-graph](#block-revise-graph) · [revise-graph](#block-revise-graph) · [seal-audit](#block-seal-audit)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| start | → | detail |
| audit | repair | await-audit-revision |
| audit | reviewed | seal-audit |
| audit-exit | finish | ^finish |
| audit-exit | formalize | ^formalize |
| await-audit-revision | ready | revise-audit-graph |
| await-local-revision | ready | revise-graph |
| detail | detailed | audit |
| detail | repair | await-local-revision |
| revise-audit-graph | selected | detail |
| revise-graph | selected | detail |
| seal-audit | sealed | audit-exit |

</details>

<a id="block-detail"></a>

### detail

![detail. 4 nodes and 3 connections.](figures/block-detail.svg)

The model adapter detail receives WorkingGraph@2 and returns a named port and its payload.

An uncertain external effect requires a receipt for the same operation before the run continues.

Fill the inference bodies or report a located defect in the assigned graph.

[detail implementation](#handler-detail)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| WorkingGraph@2 | → | detail |
| detail | detailed | Local@2 |
| detail | repair | GraphRepair@1 |

</details>

<a id="block-audit"></a>

### audit

![audit. 4 nodes and 3 connections.](figures/block-audit.svg)

The model adapter audit receives Local@2 and returns a named port and its payload.

An uncertain external effect requires a receipt for the same operation before the run continues.

Independently review the complete current NL0 and route located graph findings.

[audit implementation](#handler-audit)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Local@2 | → | audit |
| audit | repair | GraphRepair@1 |
| audit | reviewed | Audited@2 |

</details>

<a id="block-await-revision"></a>

### await-revision

![await-revision. 5 nodes and 4 connections.](figures/block-await-revision.svg)

case-controller may send repair-ready with RepairReady@1.

The handler receives the current data and the validated envelope, then selects an outcome. An identical accepted message returns the current view.

Forward the bound repair when the owning case dispatches its next revision.

[await\_revision implementation](#handler-await_revision)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| GraphRepair@1 | current state | Await valid event |
| repair-ready | RepairReady@1 | Await valid event |
| Await valid event | accepted event | await\_revision |
| await\_revision | ready | GraphRepair@1 |

</details>

<a id="block-seal-audit"></a>

### seal-audit

![seal-audit. 3 nodes and 2 connections.](figures/block-seal-audit.svg)

The python adapter seal\_audit receives Audited@2 and returns a named port and its payload.

The adapter must reuse the operation ID when retrying an external effect.

Verify the exact graph, specification and Audit A evidence at the selected revision.

[seal\_audit implementation](#handler-seal_audit)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Audited@2 | → | seal\_audit |
| seal\_audit | sealed | Audited@2 |

</details>

<a id="block-audit-exit"></a>

### audit-exit

![audit-exit. 4 nodes and 3 connections.](figures/block-audit-exit.svg)

The python adapter audit\_exit receives Audited@2 and returns a named port and its payload.

The adapter must reuse the operation ID when retrying an external effect.

Deliver the audited NL0 or pass its sealed authority to Lean.

[audit\_exit implementation](#handler-audit_exit)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Audited@2 | → | audit\_exit |
| audit\_exit | finish | Outcome@1 |
| audit\_exit | formalize | Audited@2 |

</details>

<a id="block-basis"></a>

### basis

![basis. 4 nodes and 3 connections.](figures/block-basis.svg)

The start entry of basis receives Job@1. Its named returns select the caller's output port.

[Open the internal flow](#flow-basis)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Job@1 | → | basis |
| basis | frozen | Foundation@2 |
| basis | stopped | Outcome@1 |

</details>

<a id="flow-basis"></a>

### Inside basis

![Inside basis. 5 nodes and 4 connections.](figures/flow-basis.svg)

The start entry accepts Job@1 and starts at reduce.

Called at basis. Each ^port returns to the matching outcome of its caller.

[freeze-basis](#block-freeze-basis) · [reduce](#block-reduce)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| start | → | reduce |
| freeze-basis | frozen | ^frozen |
| reduce | prepared | freeze-basis |
| reduce | stopped | ^stopped |

</details>

<a id="block-reduce"></a>

### reduce

![reduce. 4 nodes and 3 connections.](figures/block-reduce.svg)

The model adapter reduce receives Job@1 and returns a named port and its payload.

An uncertain external effect requires a receipt for the same operation before the run continues.

Finish the NL route, prepare proofs and machine-check complete native source types.  The existing independent basis review covers classification, sources, uses and exact handoff references. Findings return to the editable author before the accepted package is frozen. An author may consult the optional catalog.

[reduce implementation](#handler-reduce)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Job@1 | → | reduce |
| reduce | prepared | Foundation@2 |
| reduce | stopped | Outcome@1 |

</details>

<a id="block-freeze-basis"></a>

### freeze-basis

![freeze-basis. 3 nodes and 2 connections.](figures/block-freeze-basis.svg)

The python adapter freeze\_basis receives Foundation@2 and returns a named port and its payload.

The adapter must reuse the operation ID when retrying an external effect.

Pin the exact reviewed classification, source, type, proof and handoff; honor the optional checkpoint.

[freeze\_basis implementation](#handler-freeze_basis)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Foundation@2 | → | freeze\_basis |
| freeze\_basis | frozen | Foundation@2 |

</details>

<a id="block-publish"></a>

### publish

![publish. 9 nodes and 8 connections.](figures/block-publish.svg)

The python adapter publish receives Outcome@1 and returns a named port and its payload.

The adapter must reuse the operation ID when retrying an external effect.

[publish implementation](#handler-publish)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Outcome@1 | → | publish |
| publish | audited | Delivery@1 |
| publish | conditional | Delivery@1 |
| publish | different | Delivery@1 |
| publish | qualified | Delivery@1 |
| publish | qualified-audit | Delivery@1 |
| publish | stopped | Delivery@1 |
| publish | unconditional | Delivery@1 |

</details>

<a id="block-translate"></a>

### translate

![translate. 4 nodes and 3 connections.](figures/block-translate.svg)

The tool adapter translate receives Audited@2 and returns a named port and its payload.

An uncertain external effect requires a receipt for the same operation before the run continues.

Authors may consult strategy cards. Check helper declarations incrementally, compile the combined proof and audit the export.  Automatic translation sends a complete GRAPH\_ASSEMBLY\_PENDING round to Audit B. Lean selects the thread count for the combined YuiProof export. Audit.lean imports it for kernel inspection. Standalone graph checks retain their fragment check. Incomplete rounds keep their own repair routes.  Ordinary Lean checks default to twenty minutes and whole-file checks to thirty. Partial interface and assembly probes allow at most one minute. Local main proof and connection authors may request timeout\_seconds within the authorized cap and remaining stage and case budgets. After a native wall timeout, the same session skips identical checks at the same effective limit. Review saved feedback before revising the proof or requesting more time. Partial output cannot pass acceptance.  OS snapshots use fresh 5/15/30-second attempts. Exhausted native cleanup suspends in place for the owning AI's bound diagnosis and recheck/wait or escalation, with one delayed recheck. Advice cannot grant process exit or proof acceptance; untouched proof work and the pending native call survive. Diagnostic dispatch requests owner wake; only a fresh bound observation acknowledges takeover. Missing acknowledgement requests attention once.

[translate implementation](#handler-translate)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Audited@2 | → | translate |
| translate | discharge | Intermediate@1 |
| translate | finish | Outcome@1 |

</details>

<a id="block-basis-outline"></a>

### basis-outline

![basis-outline. 3 nodes and 2 connections.](figures/block-basis-outline.svg)

The model adapter basis\_outline receives Foundation@2 and returns a named port and its payload.

An uncertain external effect requires a receipt for the same operation before the run continues.

Assign M/E labels and retain reviewed statements and document locations in the same working graph format.

[basis\_outline implementation](#handler-basis_outline)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Foundation@2 | → | basis\_outline |
| basis\_outline | selected | WorkingGraph@2 |

</details>

<a id="block-exit-audited"></a>

### exit-audited

![exit-audited. 3 nodes and 2 connections.](figures/block-exit-audited.svg)

The exit publishes result.json and receipt.json for audited.

The file reference in inventory supplies the bytes for inventory.json.

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Delivery@1 | → | audited |
| audited | → | Verified bundle |

</details>

<a id="block-exit-conditional"></a>

### exit-conditional

![exit-conditional. 3 nodes and 2 connections.](figures/block-exit-conditional.svg)

The exit publishes result.json and receipt.json for conditional.

The file reference in inventory supplies the bytes for inventory.json.

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Delivery@1 | → | conditional |
| conditional | → | Verified bundle |

</details>

<a id="block-exit-different"></a>

### exit-different

![exit-different. 3 nodes and 2 connections.](figures/block-exit-different.svg)

The exit publishes result.json and receipt.json for different.

The file reference in inventory supplies the bytes for inventory.json.

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Delivery@1 | → | different |
| different | → | Verified bundle |

</details>

<a id="block-exit-qualified"></a>

### exit-qualified

![exit-qualified. 3 nodes and 2 connections.](figures/block-exit-qualified.svg)

The exit publishes result.json and receipt.json for qualified.

The file reference in inventory supplies the bytes for inventory.json.

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Delivery@1 | → | qualified |
| qualified | → | Verified bundle |

</details>

<a id="block-exit-qualified-audit"></a>

### exit-qualified-audit

![exit-qualified-audit. 3 nodes and 2 connections.](figures/block-exit-qualified-audit.svg)

The exit publishes result.json and receipt.json for qualified-audit.

The file reference in inventory supplies the bytes for inventory.json.

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Delivery@1 | → | qualified-audit |
| qualified-audit | → | Verified bundle |

</details>

<a id="block-exit-stopped"></a>

### exit-stopped

![exit-stopped. 3 nodes and 2 connections.](figures/block-exit-stopped.svg)

The exit publishes result.json and receipt.json for stopped.

The file reference in inventory supplies the bytes for inventory.json.

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Delivery@1 | → | stopped |
| stopped | → | Verified bundle |

</details>

<a id="block-exit-unconditional"></a>

### exit-unconditional

![exit-unconditional. 3 nodes and 2 connections.](figures/block-exit-unconditional.svg)

The exit publishes result.json and receipt.json for unconditional.

The file reference in inventory supplies the bytes for inventory.json.

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Delivery@1 | → | unconditional |
| unconditional | → | Verified bundle |

</details>

<a id="block-close"></a>

### close

![close. 3 nodes and 2 connections.](figures/block-close.svg)

The tool adapter close receives Intermediate@1 and returns a named port and its payload.

An uncertain external effect requires a receipt for the same operation before the run continues.

[close implementation](#handler-close)

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Intermediate@1 | → | close |
| close | finish | Outcome@1 |

</details>

<a id="controls"></a>

## Run controls

<a id="control-recovery"></a>

### Faults and recovery

![Faults and recovery. 4 nodes and 7 connections.](figures/control-recovery.svg)

An ordinary execution fault retains its node and diagnostic. An explicit resume retries from the saved state.

The run checks the sender, event type, contract and activation. A correctable rejection keeps the wait open. Reusing a message ID with different content is an error.

For a reconcile effect, inspect the external operation and submit its actual outcome with settle and the matching operation ID.

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Execute block | fault | Inspect diagnostic |
| Inspect diagnostic | resume | Execute block |
| Execute block | await event | Await valid input |
| Await valid input | signal | Execute block |
| Await valid input | rejected input | Await valid input |
| Execute block | unknown effect | Reconcile effect |
| Reconcile effect | settle | Execute block |

</details>

<a id="control-delivery"></a>

### Delivery, cancellation and cleanup

![Delivery, cancellation and cleanup. 5 nodes and 4 connections.](figures/control-delivery.svg)

A business exit records its named result and verifies the published bundle. Cancellation of unfinished work records its own receipt. An already published delivery is recovered if cancellation races with its final commit.

Explicit clean cancels unfinished work, verifies delivery, and removes owned working files. The delivery command can verify the retained bundle afterwards.

<details><summary>Diagram connections</summary>

| From | Port or action | To |
| --- | --- | --- |
| Business exit | verified publish | Completed receipt |
| Unfinished run | cancel | Cancelled receipt |
| Completed receipt | clean | Keep delivery |
| Cancelled receipt | clean | Keep delivery |

</details>

<a id="reference"></a>

## Technical reference

Each run pins its workflow, adapters and runtime. This guide describes the source definition identified below. Receipt status, observed paths and usage belong to individual runs.

<a id="handoffs"></a>

### Resolved handoffs

Each row is one executable outcome. Instance paths distinguish repeated calls to the same subflow. Both ends use the named contract.

| Producer | Outcome | Receiver | Contract |
| --- | --- | --- | --- |
| basis-outline | selected | nl0-local/@enter | WorkingGraph@2 |
| basis/@enter | enter | basis/reduce | Job@1 |
| basis/freeze-basis | frozen | basis-outline | Foundation@2 |
| basis/reduce | prepared | basis/freeze-basis | Foundation@2 |
| basis/reduce | stopped | publish | Outcome@1 |
| close | finish | publish | Outcome@1 |
| continue-graph | selected | nl0-local/@enter | WorkingGraph@2 |
| nl0-local/@enter | enter | nl0-local/detail | WorkingGraph@2 |
| nl0-local/audit | repair | nl0-local/await-audit-revision | GraphRepair@1 |
| nl0-local/audit | reviewed | nl0-local/seal-audit | Audited@2 |
| nl0-local/audit-exit | finish | publish | Outcome@1 |
| nl0-local/audit-exit | formalize | translate | Audited@2 |
| nl0-local/await-audit-revision | ready | nl0-local/revise-audit-graph | GraphRepair@1 |
| nl0-local/await-local-revision | ready | nl0-local/revise-graph | GraphRepair@1 |
| nl0-local/detail | detailed | nl0-local/audit | Local@2 |
| nl0-local/detail | repair | nl0-local/await-local-revision | GraphRepair@1 |
| nl0-local/revise-audit-graph | selected | nl0-local/detail | WorkingGraph@2 |
| nl0-local/revise-graph | selected | nl0-local/detail | WorkingGraph@2 |
| nl0-local/seal-audit | sealed | nl0-local/audit-exit | Audited@2 |
| outline | selected | nl0-local/@enter | WorkingGraph@2 |
| publish | audited | exit-audited | Delivery@1 |
| publish | conditional | exit-conditional | Delivery@1 |
| publish | different | exit-different | Delivery@1 |
| publish | qualified | exit-qualified | Delivery@1 |
| publish | qualified-audit | exit-qualified-audit | Delivery@1 |
| publish | stopped | exit-stopped | Delivery@1 |
| publish | unconditional | exit-unconditional | Delivery@1 |
| request-audit | selected | outline | Job@1 |
| request-conditional | selected | outline | Job@1 |
| request-unconditional | selected | basis/@enter | Job@1 |
| translate | discharge | close | Intermediate@1 |
| translate | finish | publish | Outcome@1 |

<a id="contracts"></a>

### Contract definitions

<a id="contract-Audited@2"></a>

#### Audited@2

```json
{
  "additionalProperties": false,
  "properties": {
    "authority": {
      "$ref": "urn:workflow:Binding@1"
    },
    "global": {
      "$ref": "urn:workflow:Binding@1"
    },
    "goal": {
      "enum": [
        "audit",
        "conditional",
        "unconditional"
      ]
    },
    "job": {
      "$ref": "urn:workflow:Binding@1"
    }
  },
  "required": [
    "job",
    "goal",
    "global",
    "authority"
  ],
  "type": "object"
}
```

<a id="contract-Binding@1"></a>

#### Binding@1

```json
{
  "additionalProperties": false,
  "properties": {
    "path": {
      "minLength": 1,
      "type": "string"
    },
    "sha256": {
      "pattern": "^[0-9a-f]{64}$",
      "type": "string"
    }
  },
  "required": [
    "path",
    "sha256"
  ],
  "type": "object"
}
```

<a id="contract-Delivery@1"></a>

#### Delivery@1

```json
{
  "additionalProperties": false,
  "properties": {
    "extra_premises": {
      "items": {
        "minLength": 1,
        "type": "string"
      },
      "type": "array",
      "uniqueItems": true
    },
    "inventory": {
      "$ref": "urn:workflow:blob@1"
    },
    "scope": {
      "minLength": 1,
      "type": "string"
    }
  },
  "required": [
    "scope",
    "extra_premises",
    "inventory"
  ],
  "type": "object"
}
```

<a id="contract-Foundation@2"></a>

#### Foundation@2

```json
{
  "additionalProperties": false,
  "properties": {
    "basis": {
      "$ref": "urn:workflow:Binding@1"
    },
    "goal": {
      "enum": [
        "audit",
        "conditional",
        "unconditional"
      ]
    },
    "job": {
      "$ref": "urn:workflow:Binding@1"
    }
  },
  "required": [
    "job",
    "goal",
    "basis"
  ],
  "type": "object"
}
```

<a id="contract-GraphRepair@1"></a>

#### GraphRepair@1

```json
{
  "additionalProperties": false,
  "properties": {
    "global": {
      "$ref": "urn:workflow:Binding@1"
    },
    "goal": {
      "enum": [
        "audit",
        "conditional",
        "unconditional"
      ]
    },
    "job": {
      "$ref": "urn:workflow:Binding@1"
    },
    "repair": {
      "$ref": "urn:workflow:Binding@1"
    }
  },
  "required": [
    "job",
    "goal",
    "global",
    "repair"
  ],
  "type": "object"
}
```

<a id="contract-Intermediate@1"></a>

#### Intermediate@1

```json
{
  "additionalProperties": false,
  "properties": {
    "authority": {
      "$ref": "urn:workflow:Binding@1"
    },
    "global": {
      "$ref": "urn:workflow:Binding@1"
    },
    "goal": {
      "enum": [
        "audit",
        "conditional",
        "unconditional"
      ]
    },
    "intermediate": {
      "$ref": "urn:workflow:Binding@1"
    },
    "job": {
      "$ref": "urn:workflow:Binding@1"
    }
  },
  "required": [
    "job",
    "goal",
    "global",
    "authority",
    "intermediate"
  ],
  "type": "object"
}
```

<a id="contract-Job@1"></a>

#### Job@1

```json
{
  "additionalProperties": false,
  "properties": {
    "goal": {
      "enum": [
        "audit",
        "conditional",
        "unconditional"
      ]
    },
    "job": {
      "$ref": "urn:workflow:Binding@1"
    }
  },
  "required": [
    "job",
    "goal"
  ],
  "type": "object"
}
```

<a id="contract-Local@2"></a>

#### Local@2

```json
{
  "additionalProperties": false,
  "properties": {
    "global": {
      "$ref": "urn:workflow:Binding@1"
    },
    "goal": {
      "enum": [
        "audit",
        "conditional",
        "unconditional"
      ]
    },
    "history": {
      "$ref": "urn:workflow:Binding@1"
    },
    "job": {
      "$ref": "urn:workflow:Binding@1"
    },
    "local": {
      "$ref": "urn:workflow:Binding@1"
    }
  },
  "required": [
    "job",
    "goal",
    "global",
    "local"
  ],
  "type": "object"
}
```

<a id="contract-LocalSetupReport@1"></a>

#### LocalSetupReport@1

```json
{
  "additionalProperties": true,
  "oneOf": [
    {
      "properties": {
        "configuration_published": {
          "const": true
        },
        "status": {
          "const": "READY"
        }
      },
      "required": [
        "configuration",
        "capabilities",
        "checks"
      ]
    },
    {
      "properties": {
        "configuration_published": {
          "const": false
        },
        "status": {
          "enum": [
            "NEEDS_USER_ACTION",
            "FAILED"
          ]
        }
      }
    }
  ],
  "properties": {
    "attempt": {
      "minLength": 1,
      "type": "string"
    },
    "capabilities": {
      "additionalProperties": false,
      "properties": {
        "libraries": {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        "mode": {
          "enum": [
            "nl0",
            "lean"
          ]
        }
      },
      "required": [
        "mode",
        "libraries"
      ],
      "type": "object"
    },
    "checks": {
      "type": "object"
    },
    "configuration": {
      "additionalProperties": false,
      "properties": {
        "path": {
          "minLength": 1,
          "type": "string"
        },
        "sha256": {
          "pattern": "^[0-9a-f]{64}$",
          "type": "string"
        }
      },
      "required": [
        "path",
        "sha256"
      ],
      "type": "object"
    },
    "configuration_published": {
      "type": "boolean"
    },
    "entry": {
      "const": "setup/README.md"
    },
    "mode": {
      "enum": [
        "nl0",
        "lean"
      ]
    },
    "status": {
      "enum": [
        "READY",
        "NEEDS_USER_ACTION",
        "FAILED"
      ]
    }
  },
  "required": [
    "status",
    "entry",
    "configuration_published",
    "mode",
    "attempt"
  ],
  "type": "object"
}
```

<a id="contract-Outcome@1"></a>

#### Outcome@1

```json
{
  "additionalProperties": false,
  "properties": {
    "goal": {
      "enum": [
        "audit",
        "conditional",
        "unconditional"
      ]
    },
    "job": {
      "$ref": "urn:workflow:Binding@1"
    },
    "outcome": {
      "$ref": "urn:workflow:Binding@1"
    }
  },
  "required": [
    "job",
    "goal",
    "outcome"
  ],
  "type": "object"
}
```

<a id="contract-RepairReady@1"></a>

#### RepairReady@1

```json
{
  "additionalProperties": false,
  "type": "object"
}
```

<a id="contract-Request@1"></a>

#### Request@1

```json
{
  "additionalProperties": false,
  "properties": {
    "job": {
      "$ref": "urn:workflow:Binding@1"
    }
  },
  "required": [
    "job"
  ],
  "type": "object"
}
```

<a id="contract-StrategyQuery@1"></a>

#### StrategyQuery@1

```json
{
  "additionalProperties": false,
  "properties": {
    "bank": {
      "enum": [
        "basis",
        "lean"
      ],
      "type": "string"
    },
    "ids": {
      "items": {
        "pattern": "^ST[0-9]{3,}$",
        "type": "string"
      },
      "maxItems": 3,
      "type": "array",
      "uniqueItems": true
    }
  },
  "required": [
    "bank"
  ],
  "type": "object"
}
```

<a id="contract-StrategyReply@2"></a>

#### StrategyReply@2

```json
{
  "anyOf": [
    {
      "additionalProperties": false,
      "properties": {
        "bank": {
          "enum": [
            "basis",
            "lean"
          ],
          "type": "string"
        },
        "catalog": {
          "items": {
            "additionalProperties": false,
            "properties": {
              "family": {
                "minLength": 1,
                "type": "string"
              },
              "id": {
                "pattern": "^ST[0-9]{3,}$",
                "type": "string"
              },
              "obstacle": {
                "minLength": 1,
                "type": "string"
              },
              "reference_environments": {
                "items": {
                  "additionalProperties": false,
                  "properties": {
                    "basis": {
                      "const": "historical_configuration"
                    },
                    "lean_version": {
                      "pattern": "^\\d+\\.\\d+\\.\\d+(?:-[A-Za-z0-9.-]+)?$",
                      "type": "string"
                    },
                    "mathlib_commit": {
                      "pattern": "^[0-9a-f]{40}$",
                      "type": "string"
                    }
                  },
                  "required": [
                    "lean_version",
                    "mathlib_commit",
                    "basis"
                  ],
                  "type": "object"
                },
                "minItems": 1,
                "type": "array",
                "uniqueItems": true
              },
              "revision": {
                "minimum": 1,
                "type": "integer"
              },
              "title": {
                "minLength": 1,
                "type": "string"
              }
            },
            "required": [
              "id",
              "revision",
              "title",
              "family",
              "obstacle",
              "reference_environments"
            ],
            "type": "object"
          },
          "type": "array"
        },
        "current_environment_verification_required": {
          "const": true
        },
        "reference_only": {
          "const": true
        },
        "revision": {
          "pattern": "^[0-9a-f]{64}$",
          "type": "string"
        },
        "status": {
          "const": "catalog"
        },
        "usage_notice": {
          "minLength": 1,
          "type": "string"
        }
      },
      "required": [
        "bank",
        "revision",
        "status",
        "catalog",
        "reference_only",
        "current_environment_verification_required",
        "usage_notice"
      ],
      "type": "object"
    },
    {
      "additionalProperties": false,
      "properties": {
        "bank": {
          "enum": [
            "basis",
            "lean"
          ],
          "type": "string"
        },
        "cards": {
          "items": {
            "additionalProperties": false,
            "properties": {
              "contraindications": {
                "items": {
                  "minLength": 1,
                  "type": "string"
                },
                "type": "array"
              },
              "domains": {
                "items": {
                  "minLength": 1,
                  "type": "string"
                },
                "type": "array"
              },
              "evidence": {
                "items": {
                  "additionalProperties": false,
                  "properties": {
                    "kind": {
                      "minLength": 1,
                      "type": "string"
                    },
                    "note": {
                      "minLength": 1,
                      "type": "string"
                    }
                  },
                  "required": [
                    "kind",
                    "note"
                  ],
                  "type": "object"
                },
                "type": "array"
              },
              "family": {
                "minLength": 1,
                "type": "string"
              },
              "id": {
                "pattern": "^ST[0-9]{3,}$",
                "type": "string"
              },
              "negative_example": {
                "minLength": 1,
                "type": "string"
              },
              "obstacle": {
                "minLength": 1,
                "type": "string"
              },
              "positive_example": {
                "minLength": 1,
                "type": "string"
              },
              "preconditions": {
                "items": {
                  "minLength": 1,
                  "type": "string"
                },
                "type": "array"
              },
              "procedure": {
                "items": {
                  "minLength": 1,
                  "type": "string"
                },
                "type": "array"
              },
              "reference_environments": {
                "items": {
                  "additionalProperties": false,
                  "properties": {
                    "basis": {
                      "const": "historical_configuration"
                    },
                    "lean_version": {
                      "pattern": "^\\d+\\.\\d+\\.\\d+(?:-[A-Za-z0-9.-]+)?$",
                      "type": "string"
                    },
                    "mathlib_commit": {
                      "pattern": "^[0-9a-f]{40}$",
                      "type": "string"
                    }
                  },
                  "required": [
                    "lean_version",
                    "mathlib_commit",
                    "basis"
                  ],
                  "type": "object"
                },
                "minItems": 1,
                "type": "array",
                "uniqueItems": true
              },
              "revision": {
                "minimum": 1,
                "type": "integer"
              },
              "status": {
                "minLength": 1,
                "type": "string"
              },
              "tags": {
                "items": {
                  "minLength": 1,
                  "type": "string"
                },
                "type": "array"
              },
              "title": {
                "minLength": 1,
                "type": "string"
              },
              "verification": {
                "minLength": 1,
                "type": "string"
              }
            },
            "required": [
              "id",
              "revision",
              "title",
              "family",
              "obstacle",
              "domains",
              "tags",
              "preconditions",
              "contraindications",
              "procedure",
              "verification",
              "positive_example",
              "negative_example",
              "status",
              "evidence",
              "reference_environments"
            ],
            "type": "object"
          },
          "maxItems": 3,
          "type": "array"
        },
        "current_environment_verification_required": {
          "const": true
        },
        "omitted": {
          "items": {
            "pattern": "^ST[0-9]{3,}$",
            "type": "string"
          },
          "maxItems": 3,
          "type": "array",
          "uniqueItems": true
        },
        "reference_only": {
          "const": true
        },
        "revision": {
          "pattern": "^[0-9a-f]{64}$",
          "type": "string"
        },
        "status": {
          "const": "cards"
        },
        "usage_notice": {
          "minLength": 1,
          "type": "string"
        }
      },
      "required": [
        "bank",
        "revision",
        "status",
        "cards",
        "omitted",
        "reference_only",
        "current_environment_verification_required",
        "usage_notice"
      ],
      "type": "object"
    },
    {
      "additionalProperties": false,
      "properties": {
        "bank": {
          "enum": [
            "basis",
            "lean"
          ],
          "type": "string"
        },
        "reason": {
          "minLength": 1,
          "type": "string"
        },
        "status": {
          "const": "unavailable"
        }
      },
      "required": [
        "bank",
        "status",
        "reason"
      ],
      "type": "object"
    },
    {
      "additionalProperties": false,
      "properties": {
        "bank": {
          "enum": [
            "basis",
            "lean"
          ],
          "type": "string"
        },
        "ids": {
          "items": {
            "pattern": "^ST[0-9]{3,}$",
            "type": "string"
          },
          "maxItems": 3,
          "minItems": 1,
          "type": "array",
          "uniqueItems": true
        },
        "revision": {
          "pattern": "^[0-9a-f]{64}$",
          "type": "string"
        },
        "status": {
          "const": "not_in_catalog"
        }
      },
      "required": [
        "bank",
        "revision",
        "status",
        "ids"
      ],
      "type": "object"
    },
    {
      "additionalProperties": false,
      "properties": {
        "error": {
          "minLength": 1,
          "type": "string"
        },
        "status": {
          "const": "invalid_query"
        }
      },
      "required": [
        "status",
        "error"
      ],
      "type": "object"
    }
  ]
}
```

<a id="contract-WorkingGraph@2"></a>

#### WorkingGraph@2

```json
{
  "additionalProperties": false,
  "properties": {
    "global": {
      "$ref": "urn:workflow:Binding@1"
    },
    "goal": {
      "enum": [
        "audit",
        "conditional",
        "unconditional"
      ]
    },
    "history": {
      "$ref": "urn:workflow:Binding@1"
    },
    "job": {
      "$ref": "urn:workflow:Binding@1"
    }
  },
  "required": [
    "job",
    "goal",
    "global"
  ],
  "type": "object"
}
```

<a id="contract-blob@1"></a>

#### blob@1

```json
{
  "additionalProperties": false,
  "properties": {
    "sha256": {
      "pattern": "^[a-f0-9]{64}$",
      "type": "string"
    },
    "size": {
      "minimum": 0,
      "type": "integer"
    }
  },
  "required": [
    "sha256",
    "size"
  ],
  "type": "object"
}
```

<a id="handlers"></a>

### Handler implementations

Python excerpts and docstrings come from this checkout. Model reasoning, remote services and dynamically bound implementations are opaque to static inspection.

<a id="handler-audit"></a>

#### audit

adapters.py · line 60

```python
def audit(ctx, data):
    """Independently review the complete current NL0 and route located graph findings."""
    return dispatch(ctx, data, 'audit')
```

<a id="handler-audit_exit"></a>

#### audit\_exit

adapters.py · line 52

```python
def audit_exit(ctx, data):
    """Deliver the audited NL0 or pass its sealed authority to Lean."""
    return dispatch(ctx, data, 'audit_exit')
```

<a id="handler-await_revision"></a>

#### await\_revision

adapters.py · line 39

```python
def await_revision(ctx, data, event):
    """Forward the bound repair when the owning case dispatches its next revision."""
    return routing.outcome('ready',data)
```

<a id="handler-basis_outline"></a>

#### basis\_outline

adapters.py · line 31

```python
def basis_outline(ctx, data):
    """Assign M/E labels and retain reviewed statements and document locations in the same working graph format."""
    return dispatch(ctx, data, 'basis_outline')
```

<a id="handler-close"></a>

#### close

adapters.py · line 88

```python
def close(ctx, data): return dispatch(ctx, data, 'close')
```

<a id="handler-detail"></a>

#### detail

adapters.py · line 56

```python
def detail(ctx, data):
    """Fill the inference bodies or report a located defect in the assigned graph."""
    return dispatch(ctx, data, 'detail')
```

<a id="handler-direct_outline"></a>

#### direct\_outline

adapters.py · line 27

```python
def direct_outline(ctx, data):
    """Select a working graph with each proposition's direct consumers and document locations."""
    return dispatch(ctx, data, 'direct_outline')
```

<a id="handler-freeze_basis"></a>

#### freeze\_basis

adapters.py · line 35

```python
def freeze_basis(ctx, data):
    """Pin the exact reviewed classification, source, type, proof and handoff; honor the optional checkpoint."""
    return dispatch(ctx, data, 'freeze_basis')
```

<a id="handler-publish"></a>

#### publish

adapters.py · line 89

```python
def publish(ctx, data): return dispatch(ctx, data, 'publish')
```

<a id="handler-reduce"></a>

#### reduce

adapters.py · line 19

```python
def reduce(ctx, data):
    """Finish the NL route, prepare proofs and machine-check complete native source types.

    The existing independent basis review covers classification, sources, uses
    and exact handoff references. Findings return to the editable author before
    the accepted package is frozen. An author may consult the optional catalog.
    """
    return dispatch(ctx, data, 'reduce')
```

<a id="handler-request_audit"></a>

#### request\_audit

adapters.py · line 16

```python
def request_audit(ctx, data): return dispatch(ctx, data, 'request_audit')
```

<a id="handler-request_conditional"></a>

#### request\_conditional

adapters.py · line 17

```python
def request_conditional(ctx, data): return dispatch(ctx, data, 'request_conditional')
```

<a id="handler-request_unconditional"></a>

#### request\_unconditional

adapters.py · line 18

```python
def request_unconditional(ctx, data): return dispatch(ctx, data, 'request_unconditional')
```

<a id="handler-revise_graph"></a>

#### revise\_graph

adapters.py · line 44

```python
def revise_graph(ctx, data):
    """Give the located finding to the global author. Validate revised labels and every consumer against the same frozen foundations."""
    return dispatch(ctx, data, 'revise_graph')
```

<a id="handler-seal_audit"></a>

#### seal\_audit

adapters.py · line 48

```python
def seal_audit(ctx, data):
    """Verify the exact graph, specification and Audit A evidence at the selected revision."""
    return dispatch(ctx, data, 'seal_audit')
```

<a id="handler-translate"></a>

#### translate

adapters.py · line 64

```python
def translate(ctx, data):
    """Authors may consult strategy cards. Check helper declarations incrementally, compile the combined proof and audit the export.

    Automatic translation sends a complete GRAPH_ASSEMBLY_PENDING round to
    Audit B. Lean selects the thread count for the combined YuiProof export.
    Audit.lean imports it for kernel inspection. Standalone graph checks retain
    their fragment check. Incomplete rounds keep their own repair routes.

    Ordinary Lean checks default to twenty minutes and whole-file checks to
    thirty. Partial interface and assembly probes allow at most one minute.
    Local main proof and connection authors may request timeout_seconds within
    the authorized cap and remaining stage and case budgets. After a native
    wall timeout, the same session skips identical checks at the same effective
    limit. Review saved feedback before revising the proof or requesting more
    time. Partial output cannot pass acceptance.

    OS snapshots use fresh 5/15/30-second attempts. Exhausted native cleanup
    suspends in place for the owning AI's bound diagnosis and recheck/wait or
    escalation, with one delayed recheck. Advice cannot grant process exit or
    proof acceptance; untouched proof work and the pending native call survive.
    Diagnostic dispatch requests owner wake; only a fresh bound observation
    acknowledges takeover. Missing acknowledgement requests attention once.
    """
    return dispatch(ctx, data, 'translate')
```

Workflow protocol 1 · Definition 7a007dadb75c69c4fc55d4a0a526fdd592fc23e366f3b78e04a240a9574e8b7a
