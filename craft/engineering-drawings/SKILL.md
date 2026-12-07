---
name: engineering-drawings
description: Create or revise dimensioned mechanical part drawings from CAD and fabrication requirements, with separate source verification and two-pass visual crop reviews via drawing-review. Use for manufacturing drawings, not illustrative diagrams or assembly guides.
---

# Engineering drawings

Deliver a vector manufacturing drawing of the requested part state, with
source-backed requirements and readable annotations. Use the client's PDF skill,
where it has one, for PDF authoring and rendering. The reviews below belong to
the requested drawing task; do not wire them into general build hooks or checks
on unrelated edits.

## 1. Define the finished part

Read the part's geometry source, fabrication procedure, material specification,
and applicable drawing instructions before choosing views.

- **Identify part state**: confirm whether the request is a blank, a machined
  part, or an assembly. Include secondary operations belonging to that state
  (tapping, blind drilling, countersinking, edge preparation, surface finish)
  that a cut file or simplified CAD model may omit.
- **Link to authoritative sources**: keep a short working inventory of features
  and their source parameters. Reuse source parameters directly rather than
  restating dimensions in a separate generator.
- **Keep drafting conventions explicit**: distinguish thread designations from
  pilot diameters, drill-tip depth from full-diameter depth, and actual
  requirements from conventional representations. Check published standards or
  primary technical references when a convention is uncertain; never invent a
  convention to make a drawing fit.
- **Specify tolerances deliberately**: choose units, precision, datums, and
  tolerances intentionally. Never infer a manufacturing tolerance from CAD
  precision or copy one blindly from another drawing. Name missing acceptance
  criteria specifically and preserve draft/review status while they remain open.

## 2. Compose and generate

- Choose the smallest view set that fully defines the finished part. Generate
  outlines and sections from the model or source-defined analytical geometry.
  Add sections and enlarged details where they resolve internal shape or
  small-feature depth. Tie the coordinate origin to identifiable geometry.
- Reserve annotation space before placing views. Reuse established primitives
  for text, arrowheads, leaders, dimensions, hatching, and title blocks. Keep
  manufacturing geometry separate from annotation placement. A conventional
  thread graphic never replaces its finished-thread callout.
- **Leader attachment**: for a side-attached leader, place the shoulder beside
  the first text line at mid-height with a visible gap and matching left/right
  text alignment. Direct a hole leader radially to the intended circle edge.
  Pick a clear face target rather than crowding an already dimensioned corner.
- **Leader routing**: judge the whole route, not just endpoints. For a left-hand
  label with an inclined leader, text endpoint, knee, and target should progress
  rightward (reverse for a right-hand label). Move the label or pick another
  valid point on the same face rather than doubling back; extra bends require a
  clear clearance or communication purpose. Do not apply leader routing rules to
  dimension lines or cutting-plane arrows.

## 3. Separate source verification (before visual review)

Run this pass independently before inspecting layout:

1. Trace every finished feature on the sheet back to its authoritative source
   parameter (location, size, count, and view/section direction).
2. Verify material, thickness, threads, blind/through conditions, and edge
   preparation are explicitly called out.
3. Confirm no competing controlling dimensions over-constrain a feature; mark
   derived reference dimensions explicitly as reference.
4. Confirm component vs. assembly requirements stay separated.

A valid PDF or clean render is not evidence of dimensional completeness.

## 4. Two-pass visual crop review (`drawing-review`)

Render full-sheet overviews and contextual detail crops with `drawing-review`
(on `PATH`). Build a temporary inventory of every callout, dimension, section
marker, table, and note, and map every inventory item to a crop so coverage is
explicit rather than memory-based.

Region arguments are `PAGE,NAME,X0,Y0,X1,Y1` in points from the bottom-left of
the displayed CropBox after rotation. Include neighboring geometry and adjacent
annotations in every crop—isolated letters cannot verify routing. Expand any
crop that clips a label or neighboring lines before judging it.

```sh
drawing-review path/to/part-drawing.pdf \
  --output-dir /tmp/part-review \
  --region 1,port-callout,325,465,660,625 \
  --region 1,register-callout,235,325,660,455 \
  --region 1,port-section,35,155,635,292 \
  --region 1,register-section,750,500,1180,745
```

Those crops illustrate the command; a complete new-sheet review also covers the
other inventory items, including tables, notes, and section markers.
`drawing-review` renders and records which PDF produced the images. It does not
assess drawing quality; inspect the resulting images.

- **Pass 1 — Annotation consistency**: inspect every inventory item. Check text
  attachment and alignment, arrowhead placement, symbols and linetypes, units
  and precision, feature identifiers, and every cutting-plane-to-section link.
  Distinguish intentional drafting conventions from errors. Use detail crops for
  small geometry and the full-sheet overview for type size and visual hierarchy
  at stated print scale.
- **Pass 2 — Routing and composition**: trace each leader from label to feature.
  Check directness, unnecessary reversals, tiny jogs, ambiguous targets, and
  crowding against neighboring leaders, dimension lines, extension lines,
  arrowheads, and text. Separate unavoidable crossings of part outlines from
  avoidable annotation crossings. Check witness-line origins, section hatching,
  text clearance, and overall view spacing. A route that clears every bounding
  box can still need simplification.

Batch corrections, regenerate the PDF, re-run `drawing-review`, and inspect the
updated clusters with their neighbors (plus the overview if sheet layout moved).
For narrow revisions, revisit affected crops; repeat source verification only if
dimensions, geometry, or requirements changed.

## 5. Verification checks and stop criteria

Before declaring the drawing ready, verify all of the following:

- `review-images.json` `source_sha256` matches the current PDF on disk (never
  judge stale renders from an earlier build).
- Every item in the annotation inventory was inspected in a non-clipped crop
  during both Pass 1 and Pass 2.
- All known drafting defects are resolved and every modified region was
  re-inspected in its final render.
- Report exact unresolved requirements (e.g., open tolerances or unapproved
  review status) and state specifically which features and crops were verified.
  Do not equate two reviews with a guarantee of correctness.
- Do not ask the user to perform routine annotation cleanup as an approval step.
