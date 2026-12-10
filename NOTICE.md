# Notice

This repository is a modified version of [OpenProject](https://github.com/opf/openproject)
18.0.0, made by the Adaptive UI Team for a university final-year project. It adds an
assistant that changes the OpenProject interface from plain-language requests.

It is not affiliated with or endorsed by OpenProject GmbH. "OpenProject" is a
trademark of OpenProject GmbH and is used here only to name the software this work is
based on.

## License

OpenProject is licensed under the GNU General Public License version 3 (see
[`LICENSE`](LICENSE) and [`COPYRIGHT`](COPYRIGHT)). This modified version, including
everything the Adaptive UI Team added, is licensed under the same terms:

> Adaptive UI for OpenProject
> Copyright (C) 2026 the Adaptive UI Team
>
> This program is free software; you can redistribute it and/or modify it under the
> terms of the GNU General Public License version 3.
>
> This program is distributed in the hope that it will be useful, but WITHOUT ANY
> WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
> PARTICULAR PURPOSE. See the GNU General Public License for more details.

OpenProject's own copyright notices are kept unchanged in every file that has one.

## What was added

| Path | What it is |
|---|---|
| `adaptive_ui_service/`, `main.py`, `requirements.txt` | The adaptive UI service (FastAPI): intent normalization, fast path, slow path, governance and the change store |
| `modules/adaptive_intent_widget/` | OpenProject module that embeds the widget and signs the logged-in user |
| `widget/` | The chat widget that applies approved changes in the browser |
| `scripts/` | Index build and evaluation benchmarks |
| `docs/` (new files), `sprints/`, `CONTRACTS.md`, `SPRINT_PROCESS.md`, `ENVIRONMENT_NOTES.md` | Project documentation and evaluation results |
| `.github/workflows/ci.yml`, `.pre-commit-config.yaml` | Python CI and pre-commit hooks |

## OpenProject files that were modified

Each change is part of this repository's git history. Code files also carry a
"Modified by the Adaptive UI Team" comment.

| File | Date | Change |
|---|---|---|
| `config/initializers/content_security_policy.rb` | 2026-11-29 | `connect-src` allows the adaptive UI service set in `ADAPTIVE_UI_BFF_URL` |
| `lib/api/v3/roles/role_representer.rb` | 2026-11-12 | A role exposes its permissions in API v3 |
| `Gemfile.modules`, `Gemfile.lock` | 2026-11-29 | Adds the `openproject-adaptive_intent_widget` module |
| `.github/workflows/rubocop-core.yml` | 2026-10-22 | The checkout keeps its credentials |
| `.gitignore` | 2026-10-22, 2026-11-28 | Ignores the service's `.env`, its built index and Python caches |
| `.editorconfig` | 2026-12-04 | Python indentation |
| `.env.example` | 2026-12-06 | `ADAPTIVE_UI_SHARED_SECRET` |
| `CONTRIBUTING.md` | 2026-10-15 | Replaced with the team's contribution process |
| `README.md` | 2026-10-22, 2026-10-27, 2026-12-10 | This repository's notice and CI badge |

## Third-party components

The service's Python dependencies (`requirements.txt`) are under the MIT, BSD or
Apache-2.0 licenses, which are compatible with GPLv3. The embedding model
[`sentence-transformers/all-MiniLM-L6-v2`](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)
is licensed under Apache-2.0 and is downloaded at run time, not included here. The
slow path calls the Google Gemini API, which is governed by Google's API terms; no key
is included in this repository.
