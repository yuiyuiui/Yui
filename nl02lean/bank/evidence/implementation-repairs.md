# Local implementation repairs

These are retrospective observations under the recorded reference environment.
The exercise changed the proof body while keeping the statement and surrounding
declarations fixed. Comparing adjacent attempts suggests the following checks.

* An explicit definitionally equal target exposed the subterm needed by a rewrite.
  In other cases a separate equality or a proof of a side condition was necessary.
* Unexpected instance goals disappeared after disambiguating notation. Stuck
  goals also occurred with underspecified types. Instance search can consume
  its own budget independently of the enclosing check.
* Checking binder order exposed omitted data arguments. Dot notation occasionally
  selected a receiver other than the one the author intended.
* Exposing an algebraic relation or naming a sign premise made elementary
  reasoning possible when the original automation could not close a goal.
* A slow application could sometimes be replaced by forward composition of typed
  pieces. Factoring a small independent calculation out of a large context
  provided a separate way to narrow expensive elaboration.

Selection favored interpretable edits. A later successful attempt may include
other changes. Local reproduction of an error or of a successful reference
does not establish why it happened, the benefit of advice, or transfer to new
tasks. Retain source material and measurements only with the private evaluation.
