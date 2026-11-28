# Contributing to Job Hunter

Direct pushes to `main` are blocked. All changes must go through a Pull Request and be approved by the repository maintainer (`@sandeep-logs`).

## Workflow

1. **Fork** this repository and create a feature branch from `main`:
   ```bash
   git checkout -b feat/your-change
   ```
2. **Make your changes** and verify unit tests pass:
   ```bash
   python -m unittest discover -s tests
   ```
3. **Ensure no personal data is staged** (`apply_profile.yaml`, `apply_learnings.yaml`, `credentials/*.json`, `apply/resume/*.pdf`).
4. **Open a Pull Request** targeting `main`. CI (`test`) must pass and `@sandeep-logs` must approve before merging.
