# Repository Guidelines

## Project Structure & Module Organization

- `click_log/` contains Django settings, root URLs, and entry points. `accounts/` owns authentication and user management.
- `click_log_view/` owns journal schemas, queries, views, and dashboard widgets. SQLite stores users and journal configuration. ClickHouse stores records in one table per journal.
- `click_log_bind/` manages integration instances, workers, and field mappings. Packages live in `integrations/<package_id>/`. Follow the protocol in `integrations/README.md`.
- Django templates live in `templates/`, with browser code and styles in `static/js/` and `static/css/`.

## Build, Test, and Development Commands

- `python -m venv venv` creates a virtual environment. On Windows PowerShell, activate it with `.\venv\Scripts\Activate.ps1`, then run `python -m pip install -r requirements.txt`.
- `python manage.py migrate` applies Django migrations. Run `python manage.py createsuperuser` to create the first administrator.
- `python manage.py runserver` starts the local app. Set the `CLICKHOUSE_*` environment variables documented in `README.md`. Optionally run `python manage.py demo_journal` against a development database to seed sample records.
- `python manage.py check` validates Django configuration. Browser assets are served directly and have no build step.

## Coding Style & Naming Conventions

Use four spaces in Python, `snake_case` for functions and variables, and `PascalCase` for classes. Follow the surrounding style in templates, CSS, and JavaScript. Keep user-facing text in Russian. Use the existing ClickHouse query helpers for identifier quoting and parameter binding. The repository has no configured formatter or linter.

## Testing Guidelines

Run `python manage.py test`. The current checkout discovers no automated tests and defines no coverage threshold. Put regression tests in the relevant app's `tests.py` or `tests/test_*.py` and name test methods `test_*`. Mock ClickHouse for isolated tests. For end-to-end integration checks, follow `integrations/text_udp/README.md`. The Windows sender in `integrations_test/text_udp/main.py` requires `psutil`.

## Commit & Pull Request Guidelines

Recent commits use short Russian summaries such as `столбчатая диаграмма`. Keep commits focused. Describe the behavior change and verification in the pull request, link any relevant issue, and attach screenshots for visual changes. Keep local credentials and generated data out of commits.

## CodeGraph

When `.codegraph/` exists, use `codegraph_explore` or `codegraph explore "<symbol or question>"` before searching or reading source files. Skip CodeGraph when the index is absent.
