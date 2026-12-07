# Contributing

Thanks for helping! The most valuable contributions right now are **camera compatibility reports**:
run `apexwatch probe` against your camera and open a
[Camera compatibility report](https://github.com/Builders-N-Bots/apexwatch/issues/new?template=camera_report.yml),
whether it works or not.

## Development setup

```bash
git clone https://github.com/Builders-N-Bots/apexwatch.git
cd apexwatch
python3 -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m pytest -q
```

No camera needed: `apexwatch simulate` runs a fake camera that speaks the same protocol, and the
end-to-end tests use it.

## Pull requests

* Keep each pull request focused on one change.
* Add or update tests for behaviour changes; `python -m pytest -q` must pass (CI runs it on Linux and Windows).
* Update `config.example.yaml` and the docs when you add or change an option.
* Never include real tokens, camera UUIDs/MAC addresses, packet captures with identifiers, or vendor
  firmware/APK files.

## Adding a notification destination

Subclass `Destination` in `apexwatch/notify/`, implement `send()`, register it in `REGISTRY`
(`apexwatch/notify/__init__.py`), add an example to `config.example.yaml` and a section to
`docs/NOTIFICATIONS.md`, and test it against the fake HTTP server in `tests/conftest.py`.

By contributing you agree that your contribution is licensed under the MIT License.
