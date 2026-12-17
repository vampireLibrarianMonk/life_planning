## TITLE

docs(design): writer owner record, exhaustive model, and alternatives for east return

## DESCRIPTION

Design only, no production change. Answers Drill A's split brain: a returning east
becomes a second primary. Proposes an owner record that east reads before it
restores, and that doubles as the all-clear for fail-back.

## What is in it

- `deploy/design/owner_model.py`: an exhaustive model (about 30,000 states per
  policy, 23 s) of operator steps, crashes, process freezes, S3 blackouts, an
  unreachable west and an operator who cannot see east.
- `next_steps/writer_owner_design.md`: the design, the results, alternatives from
  primary sources, and the live test plan.

## Results that change the earlier proposal

- Today's design fails safety exactly as the drill did.
- A record read only at boot still allows two writers.
- **A lease is required.** Without it, west cannot take over from a live east that
  cannot read the record.
- **The "ask west's /api/health" fallback adds nothing**, so it is dropped.
- Writing the record before deploying west, and west's drain, are each needed:
  removing either makes the model fail.
- Every mutant fails a property, so the checker can see the failures it rules out.

## Alternatives

Fencing tokens, leader leases (Patroni), LiteFS, Route 53 ARC routing controls,
calculated health checks, active-active, automatic promotion. ARC costs about
$1,800 a month and is rejected. See the note for each verdict.

## Not proven

The model is untimed, so the lease and drain lengths (proposed 20 s and 25 s) are
only tested live. A process freeze is modelled but not run on real containers.
The model was written by the same person who wrote the design.
