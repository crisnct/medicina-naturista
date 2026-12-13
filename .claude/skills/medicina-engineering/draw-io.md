# draw.io diagrams

Read repository-root `AGENTS.md` and `.claude/README.md` first.

The format of every diagram in this repository, in `architecture/` or ad hoc. For what an
architecture diagram may claim and how it is verified, read [architecture.md](architecture.md)
too.

## When a diagram is the right answer

When the user asks for one, or when the thing being explained is a graph — components
with edges between them, a state machine, a flow with branches. Prose and tables remain
the normal way to answer a question in this repository; a diagram is an addition to an
explanation, not a replacement for one. Do not convert a three-paragraph answer into a
diagram because the subject happens to have several parts.

## Output format

Write the XML directly — a complete `mxfile` the user can open:

```xml
<mxfile host="app.diagrams.net">
  <diagram name="Page-1">
    <mxGraphModel dx="800" dy="600" grid="1" gridSize="10" page="1"
                  pageWidth="1100" pageHeight="850">
      <root>
        <mxCell id="0"/>
        <mxCell id="1" parent="0"/>
        <mxCell id="node1" value="Label" style="rounded=1;whiteSpace=wrap;html=1;"
                vertex="1" parent="1">
          <mxGeometry x="40" y="40" width="160" height="60" as="geometry"/>
        </mxCell>
        <mxCell id="edge1" style="edgeStyle=orthogonalEdgeStyle;html=1;"
                edge="1" parent="1" source="node1" target="node2">
          <mxGeometry relative="1" as="geometry"/>
        </mxCell>
      </root>
    </mxGraphModel>
  </diagram>
</mxfile>
```

Rules that keep a generated file openable and readable:

- `<mxCell id="0"/>` and `<mxCell id="1" parent="0"/>` must both be present; every other
  cell has `parent="1"`.
- Every vertex needs an explicit `x`, `y`, `width`, `height`. There is no auto-layout —
  place nodes on a grid yourself and leave room for labels, or boxes overlap and text
  clips.
- Edges reference `source` and `target` by cell id, with `<mxGeometry relative="1"
  as="geometry"/>`.
- Ids are unique and stable; an edge pointing at a missing id makes the file unopenable.
- Escape `&`, `<`, `>` in labels (`&amp;`, `&lt;`, `&gt;`).
- One page for an ad-hoc diagram. The `architecture/` diagrams use a page per former sheet:
  the flow, its details, its contracts, the attachments.
- In `architecture/`, text is visible, not only a tooltip: titles in the flow's boxes, the full
  explanations in cards. A box with a tooltip or a link is a `UserObject` around its `mxCell`.
- A link to another page is `data:page/id,<diagram id>`; keep diagram and cell ids stable.

## Tooling — read this before claiming anything is rendered

No draw.io program is installed in this checkout, but a file can be rendered in the built-in
browser: a local HTML page with a `<div class="mxgraph" data-mxgraph='{"xml": "..."}'>` and the
script `https://viewer.diagrams.net/js/viewer-static.min.js`, served by a preview server (a
`file://` page has no network access). The diagram stays in the page. Take a screenshot of every
page and check that no text is taller than its box. If you did not render it, say so.

What to check in any case: the XML parses, cell ids are unique, and every edge's `source` and
`target` resolve to a cell that exists.

```bash
python -c "
import xml.etree.ElementTree as ET
t = ET.parse('diagram.drawio'); r = t.getroot()
ids = {c.get('id') for c in r.iter()}
bad = [(c.get('id'), e) for c in r.iter('mxCell')
       for e in (c.get('source'), c.get('target')) if e and e not in ids]
print('cells:', len(ids), '| dangling refs:', bad or 'none')
"
```

## Placement

Architecture diagrams go in `architecture/` and are listed in `architecture/README.md`. An
ad-hoc diagram goes next to what it documents, or where the user asks. A throwaway diagram for a
PR comment does not need committing at all — the XML in the reply is enough.
