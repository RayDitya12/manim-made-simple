"""A deliberate failure: the ROADMAP 5.2 merge-block demonstration.

This file exists only on the `test/protection-drill` branch. It is never merged, and it
proves that the three required status checks on `main` really do refuse a red pull request.
"""


def test_ci_must_be_green_before_main_changes() -> None:
    raise AssertionError(
        "protection drill for ROADMAP 5.2: this failure is intentional so that lint, "
        "pytest (ubuntu-latest) and pytest (windows-latest) are required before merging."
    )
