# Contributing

Thanks for helping! The most useful contributions are **test reports for more switch
models** and **new vendors**.

## Report a model

Open an issue with the *Switch model report* template: vendor, model, firmware, UniFi
Network version and what worked (adoption, ports, clients, PoE, power-cycle). Remove
serial numbers, MACs and IPs you do not want public.

## Development

```sh
uv sync --extra dev
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

- Python 3.12+, line length 100, `ruff` for lint and format.
- Tests never contact real switches or controllers; use fakes like `FakeSwitch` in
  `tests/unit/test_hikvision.py`.
- Never log or return secrets; vendor errors use fixed codes (`core/errors.py`).
- New vendor: follow [docs/adding-a-vendor.md](docs/adding-a-vendor.md).

## Releases

Version is in `pyproject.toml`. Tagging `vX.Y.Z` on `main` builds and pushes the
multi-arch image to `ghcr.io/m4ary/switchbridge` and creates a GitHub release.
