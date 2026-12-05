# Release checklist

- Run `python run.py` with CPython 3.11.9; verify all tests and HTML generation within 180 seconds.
- Commit implementation, evidence JSONs, runtime lock, source, tests and docs. Do not commit `data/raw/` archives or provider-restricted derived reports/model cells, virtual environment, bytecode, generated dashboards or credentials. Check staged names and ignored paths before committing.
- Verify the native Windows sample run on the exact implementation revision. Docker is optional and is not verified by the native runner.
- Generate `SUBMISSION.md` from the template with candidate-supplied full name, roll and the verified implementation commit SHA; review the report and confirm all AI tools used. Word count must be at most 800.
- A commit cannot normally contain its own exact Git SHA in its tracked report. Use the verified implementation SHA in the header, transparently distinguish the report-only commit, and confirm the convention with the coordinator if they require the final hash in the report. The exact final SHA submitted externally is the authoritative checkout target.
- Commit the reviewed report, rerun `python run.py`, push before the deadline, check working tree and remote HEAD, confirm public reviewer access and submit the exact final SHA to the assigned coordinator with candidate name/roll, Problem 3 title and repository URL. No changes after cutoff.
- Prepare to defend limitations: synthetic generator dependence, negative historical cost-aware results, empirical low turnover/open inventory, original synchronous LOBSTER cancellations, L2 ambiguity and lack of independent holdout, no real tournament protocol, no live execution and sequential (not concurrent) scaling.
