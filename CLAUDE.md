# CLAUDE.md

## Project Overview
ZandrEA is a ongoing software development project for automated fault detection and diagnostics (AFDD) of the complex heating, ventilating, and air-conditioning (HVAC) systems in large commercial buildings. The local Git repo of the project consists of directories and files in a project root directory (from now on called '[proot]'). In future phases of the project ZandrEA instances will use an industrial communication protocol to read data in real time from building automation system (BAS) sensors. Currently, data values come directly from a CSV-format file holding real-time sensor readings that typically is executed (read and processed) faster than real time. A running ZandrEA instance (application) consists of several Docker services as defined in the file '[proot]/docker-compose.yml'.

## Follow These Repository and Branch Conventions:
Any ZandrEA local repo has one or more of the following branches:
- `main`: Project baseline branch that I access and that you are forbidden to access.
- `develop`: Development branch that I access but to you is "read-only".
- Short-lived working branches with names beginning in "dv". To you those are "read-only".
- Short-lived working branches with names beginning in "cc". You have both "read" and "write" access only to those.
- **Do not run `git checkout`, `git reset`, `git add`, or `git commit` unless explicitly asked.**

## Build and Run a ZandrEA application as Follows:
```bash
# Build and start containers:
make docker-up

# Stop containers / inspect logs (adjust if wrapped in scripts or Makefile targets):
make docker-down

# Run ZandrEA application driver/data file reader, given an example data file:
python3 [proot]/EAd/tests/ead-push-date-time-ahu-vav-from-csv.py <flags-as-needed> [proot]/EAd/test/testdata/ibal_ahu2Fault_250709_si.csv

# Frontend checks (run inside <path/to/frontend-dir> or frontend container) [TBD]
```

## Follow These Primary Guardrails:
- **Protect the C++ backend and API contract:** Do not modify any file inside directory '[proot]/libEA/'.
- **Keep diffs minimal:** Fix the reported issue without refactoring unrelated components, reformatting untouched files, or introducing new dependencies without asking first.
- **Verify after editing:** Run the narrowest relevant build, lint, or CLI smoke test after edits and report exact output. If Docker must be rebuilt to pick up a change, state that clearly.

## Follow These Instructions Regarding Diagnostics and Temporary Files
- Do not edit `.gitignore` for your own scratch files; keep local diagnostic samples excluded via `.git/info/exclude`.
- Do not stage for commit any credential, API key, token, or internal URL.