# AGENTS.md

Rules and a project map for coding agents and human contributors. Read this file before you change code.

## Project

House Fingerprint is a Home Assistant integration. It measures the heat balance of rooms and of the whole house from long-term statistics. [docs/design.md](docs/design.md) explains the method and why it was selected.

## Commands

You need [uv](https://docs.astral.sh/uv/) and Node.js.

| Task    | Command                                                                   |
| ------- | ------------------------------------------------------------------------- |
| Install | `uv venv --python 3.14 && uv pip install -r requirements-development.txt` |
| Test    | `uv run --no-project pytest -n auto`                                      |
| Types   | `uv run --no-project mypy`                                                |
| Lint    | `uv run --no-project pre-commit run --all-files`                          |

CI runs the same checks, HACS validation and hassfest.

## Project map

All paths are in `custom_components/house_fingerprint/`, except the tests.

| Path                                 | Contents                                                       |
| ------------------------------------ | -------------------------------------------------------------- |
| `core.py`                            | The method. Plain Python with no Home Assistant import         |
| `coordinator.py`                     | Reads the recorder and makes one report                        |
| `config_flow.py`                     | Settings, and subentries for rooms, heating curves and changes |
| `discovery.py`                       | Finds the thermometers and settings for the setup              |
| `advice.py`                          | What to do next, the next curve setting and the summary        |
| `sensor.py`                          | Sensors from the report                                        |
| `services.py`                        | Actions: results and meter readings                            |
| `reminder.py`                        | Weekly notification that takes a reading as a reply            |
| `frontend/house-fingerprint-card.js` | The card. No build step                                        |
| `translations/en.json`               | All texts of the integration                                   |
| `tests/test_changes.py`              | What is claimed after a change, and what is not                |
| `tests/simulation.py`                | A simulated house with a known heat loss                       |

## Rules

1. Do not store results. Calculate them from the statistics, so that a better method also improves old results.
2. Do not control the heating.
3. Test a change of the method against the simulated house, and update `docs/design.md`.
4. Never suggest a heating curve from the needed flow temperature. `next_step` in `core.py` tells why.
5. The card repeats `room_at` from `core.py` for its slider. Change both. `tests/test_card.py` compares them.
6. Show no change of the heat loss without its error.
7. Never commit data from a real home.
8. Write docs and texts in plain English: short sentences, active voice, one idea for each sentence.
9. Note user-facing changes under `Unreleased` in `CHANGELOG.md`.

## Releases

Each merge to `main` that changes `custom_components/` releases the next minor version after CI passes. For a patch or major release, set `version` in `manifest.json` in the pull request.
