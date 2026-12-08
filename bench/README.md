# Split-view POC benchmarks (branch claude/project-thread-wjy0pe)

- split-bench.js: a tiny mod (install as mods/bench with doc.js and a mod.json) that
  compares one view vs a retained child doc view vs per-block views. Run with
  run-split-bench.sh MODE CHANGE [doc].
- instrument.py main.js: adds props.bench (gutter | hover | sel) to a copy of
  Margin: 200 notify→frame cycles, logs render JS. run-margin-bench.sh DOC SCENARIO
  reports JS per render plus herdr-app CPU and wall time per frame.
