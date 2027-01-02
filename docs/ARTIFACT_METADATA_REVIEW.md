# AutoDev reviewer artifact-type consistency

Draft-only; no generated code or SQL runs. Reconciled agent artifact suffix with declared language before emitting the review manifest. Previously, a .py artifact could be tagged as SQL (and vice versa), weakening provenance and downstream evidence interpretation. The new allowlist rejects mismatches before calculating the manifest. It does not establish an execution sandbox or safe deployment.

Run the isolated contract: `python -m pytest -q tests/test_artifact_metadata.py` (FastAPI and pytest required). These tests operate on inert synthetic strings and hash metadata only. Full orchestrator integration, tenant-authenticated runtime, frontend, and independent sandbox remain release gates.

Independent cloud execution on 2 January 2027: **6 passed in 1.04 seconds** using exact source plus this patch; no generated artifact executed.
