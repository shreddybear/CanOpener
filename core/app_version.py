"""The app release tag this build ships with.

The update check (core/updates.py) compares this against the newest app-*
release on GitHub to decide whether "New version available" should be shown.
It is a single constant the release process bumps on every app release,
alongside the data tag in core/pieces.json — keep the two in step.
"""

APP_TAG = "app-2027-01-01"
