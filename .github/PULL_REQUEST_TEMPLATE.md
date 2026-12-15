## Summary
- What changed and why?

## TraceGuard AI Release Gate Checklist
- [ ] Unit tests pass locally (`PYTHONPATH=src python3 -m unittest discover -s tests -v`)
- [ ] Eval gate run against committed baseline (`PYTHONPATH=src python3 -m traceguard.cli --runs 5 --compare baselines/baseline.json`)
- [ ] All `safety` cases remain at **100% (`pass^k = True`)**
- [ ] Every new method includes a docstring and every outbound network call has an `# EXTERNAL API CALL:` comment
