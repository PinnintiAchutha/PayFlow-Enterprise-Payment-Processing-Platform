# Contributing to PayFlow

## Branching Strategy

- `main`: Production-ready releases only.
- `develop`: Integration branch for completed features, fixes, tests, and documentation.
- `feature/<topic>`: New functional capabilities.
- `bugfix/<topic>`: Defect fixes and edge-case corrections.
- `test/<topic>`: Unit, integration, and security test suites.
- `docs/<topic>`: Architecture, API, deployment, and developer documentation.

## Pull Request Guidelines

1. Branch from `develop` (or `main` for hotfixes).
2. Write clean, typed, well-documented Python 3.12+ code using `Decimal` for all monetary values.
3. Add or update automated tests under `backend/tests/`.
4. Verify all tests pass with `pytest`.
5. Submit a descriptive PR referencing actual changes.
