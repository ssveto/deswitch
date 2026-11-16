"""Pure presentation tests: no Qt, no subprocess, only JSON artifacts."""

from __future__ import annotations

from deswitch.core.events import Event, Progress
from deswitch.gui import present

PLAN = {
    "plan_version": 1,
    "profile": "kde",
    "tier": "core",
    "packages": ["plasma-desktop", "dolphin", "kate"],
    "previously_present": ["kate"],
    "excluded": ["sddm-kcm"],
    "download_bytes": 1536 * 1024 * 1024,
    "snapshot": {"requested": True, "tool": "snapper", "config": "root"},
    "display_manager": {
        "existing": None,
        "enable": "sddm",
        "action": "install",
        "reason": "no display manager detected",
    },
    "warnings": ["no polkit agent detected"],
    "created_at": "2026-11-15T20:04:11+00:00",
}

REMOVAL = {
    "version": 1,
    "profile": "kde",
    "tier": "core",
    "status": "complete",
    "packages": ["plasma-desktop", "dolphin"],
    "shared": ["kate"],
    "orphans": ["libkscreen", "packagekit-qt6"],
}


def rows_to_dict(rows):
    return dict(rows)


def test_plan_rows_cover_every_field_the_user_approves():
    rows = rows_to_dict(present.plan_rows(PLAN, session=False))

    assert rows["Profile"] == "kde (tier core)"
    assert "3 to install" in rows["Packages"]
    assert "1.5 GiB" in rows["Packages"]
    assert "1 already present" in rows["Packages"]
    assert rows["Session"] == "not present yet"
    assert rows["Snapshot"] == "snapper (config root), automatic"
    assert rows["Display manager"] == (
        "none found; would install and enable sddm - no display manager detected"
    )
    assert rows["Excluded"] == "sddm-kcm"
    assert rows["Warning"] == "no polkit agent detected"


def test_plan_rows_keep_an_existing_display_manager():
    plan = {**PLAN, "display_manager": {"existing": "gdm", "action": "keep", "reason": ""}}

    rows = rows_to_dict(present.plan_rows(plan))
    assert rows["Display manager"] == "gdm (kept, never changed)"


def test_plan_rows_report_a_missing_snapshot_tool():
    plan = {**PLAN, "snapshot": {"requested": False}}

    rows = rows_to_dict(present.plan_rows(plan))
    assert "no snapshot tool" in rows["Snapshot"]


def test_plan_noop_means_no_packages_and_no_dm_to_enable():
    assert present.plan_is_noop({"packages": [], "display_manager": {"enable": None}}) is True
    assert present.plan_is_noop({"packages": [], "display_manager": {"enable": "sddm"}}) is False
    assert present.plan_is_noop({"packages": ["kate"]}) is False


def test_snapshot_request_is_boolean_and_defaults_to_false():
    assert present.snapshot_requested(PLAN) is True
    assert present.snapshot_requested({"snapshot": {"requested": False}}) is False
    assert present.snapshot_requested({"snapshot": "nope"}) is False
    assert present.snapshot_requested({}) is False


def test_plan_rows_tolerate_unknown_shapes():
    rows = present.plan_rows({"profile": 5, "packages": "nope", "snapshot": 3})
    values = rows_to_dict(rows)
    assert values["Profile"] == "? (tier ?)"
    assert "0 to install" in values["Packages"]


def test_removal_rows_and_payload():
    rows = rows_to_dict(present.removal_rows(REMOVAL))

    assert rows["Profile"] == "kde (tier core, status complete)"
    assert rows["Would remove"] == "2 packages"
    assert "1 shared with another profile" in rows["Kept"]
    assert rows["Orphans"].startswith("2 (the package manager removes them too)")

    assert present.removal_payload(REMOVAL) == {
        "plan_version": 1,
        "profile": "kde",
        "packages": ["plasma-desktop", "dolphin"],
    }


def test_removal_of_nothing_is_reported_as_state_only():
    rows = rows_to_dict(present.removal_rows({**REMOVAL, "packages": []}))
    assert rows["Would remove"] == "nothing (state only)"


STATUS = {
    "version": 1,
    "profiles": [
        {
            "id": "gnome",
            "name": "GNOME",
            "desktop_token": "GNOME",
            "session": False,
            "installed": False,
        },
        {
            "id": "kde",
            "name": "KDE Plasma",
            "desktop_token": "KDE",
            "session": True,
            "installed": True,
            "status": "complete",
            "tier": "recommended",
            "added": 120,
            "drift": [],
        },
    ],
}


def test_status_helpers_select_installed_profiles_and_labels():
    assert [row["id"] for row in present.installed_profiles(STATUS)] == ["kde"]
    assert present.profile_label(STATUS["profiles"][0]) == "GNOME (gnome)"
    assert present.profile_label(STATUS["profiles"][1]) == "KDE Plasma (kde) - installed"
    assert present.session_of(STATUS, "kde") is True
    assert present.session_of(STATUS, "gnome") is False
    assert present.session_of(STATUS, "niri") is None


def test_status_helpers_tolerate_a_broken_document():
    assert present.status_rows({"profiles": "nope"}) == []
    assert present.installed_profiles({}) == []


def test_apps_rows_and_change_lines():
    report = {
        "version": 1,
        "dry_run": True,
        "counts": {"write": 2, "remove": 1, "skip": 3, "conflict": 1},
        "changes": [
            {"kind": "override", "name": "dolphin.desktop", "action": "write", "reason": ""},
            {
                "kind": "mime",
                "name": "kde-mimeapps.list",
                "action": "conflict",
                "reason": "edited",
            },
        ],
        "refresh": {"ok": False, "missing": True},
    }

    rows = rows_to_dict(present.apps_rows(report))
    assert rows["Written"] == "2"
    assert rows["Removed"] == "1"
    assert rows["Skipped"] == "3"
    assert rows["Conflicts"] == "1"
    assert "dry run" in rows["Mode"]
    assert "re-login" in rows["Database"]

    assert present.change_lines(report) == [
        "write    override dolphin.desktop",
        "conflict mime     kde-mimeapps.list  edited",
    ]


def test_describe_progress_covers_every_phase():
    progress = Progress()
    assert present.describe_progress(progress) == "Starting..."

    progress.apply(Event("phase", {"name": "snapshot", "state": "start"}))
    assert present.describe_progress(progress) == "Snapshot (start)"

    progress.apply(Event("phase", {"name": "install", "state": "start", "total": 4}))
    progress.apply(Event("pkg", {"name": "dolphin", "current": 2, "total": 4}))
    assert present.describe_progress(progress) == "Install 2/4 dolphin"

    progress.apply(Event("log", {"line": "downloading"}))
    assert present.describe_progress(progress) == "Install 2/4 dolphin"

    progress.apply(Event("error", {"code": "pacman_failed", "detail": "boom"}))
    assert present.describe_progress(progress) == "Failed: pacman_failed: boom"

    done = Progress()
    done.apply(Event("done", {"exit": 3}))
    assert present.describe_progress(done) == "Finished with exit code 3"

    ok = Progress()
    ok.apply(Event("done", {"exit": 0}))
    assert present.describe_progress(ok) == "Finished"


# -- header, installed rows, review ---------------------------------------

import datetime as dt  # noqa: E402

NOW = dt.datetime(2026, 11, 16, 12, 0, tzinfo=dt.UTC)


def test_human_age_turns_iso_stamps_into_readable_text():
    assert present.human_age("2026-11-16T01:00:00Z", now=NOW) == "today"
    assert present.human_age("2026-11-15T23:00:00Z", now=NOW) == "yesterday"
    assert present.human_age("2026-11-13T20:00:00Z", now=NOW) == "3 days ago"
    assert present.human_age("2026-10-17T20:00:00Z", now=NOW) == "17 Oct 2026"
    assert present.human_age("", now=NOW) == ""
    assert present.human_age("not a stamp", now=NOW) == ""


def test_is_current_desktop_reads_the_colon_separated_list():
    assert present.is_current_desktop("KDE", "KDE") is True
    assert present.is_current_desktop("KDE:Plasma", "KDE") is True
    assert present.is_current_desktop("GNOME", "KDE") is False
    assert present.is_current_desktop("kde", "KDE") is True
    assert present.is_current_desktop("", "KDE") is False


def test_installed_view_reports_packages_age_drift_and_delete_state():
    row = {
        "id": "kde",
        "name": "KDE Plasma",
        "status": "complete",
        "added": 16,
        "drift": [],
        "installed_at": "2026-11-13T20:00:00Z",
    }

    view = present.installed_view(row, current=False, now=NOW)
    assert view["name"] == "KDE Plasma"
    assert view["meta"] == "16 packages · installed 3 days ago"
    assert view["warn"] == ""
    assert view["current"] is False
    assert view["can_remove"] is True

    current = present.installed_view(row, current=True, now=NOW)
    assert current["can_remove"] is False

    drifted = present.installed_view(
        {**row, "added": 1, "drift": ["nautilus"]}, current=False, now=NOW
    )
    assert drifted["meta"].startswith("1 package ·")
    assert drifted["warn"] == "1 package missing"


def test_installed_view_tolerates_a_removed_entry():
    view = present.installed_view({"id": "kde", "status": "removed"}, current=False, now=NOW)
    assert view["can_remove"] is False
    assert view["meta"] == ""


def test_plan_summary_carries_tier_packages_and_size():
    assert present.plan_summary(PLAN) == "core tier · 3 packages · 1.5 GiB download"
    assert present.plan_summary({**PLAN, "download_bytes": 0}) == "core tier · 3 packages"
    assert present.plan_summary({}) == "? tier · 0 packages"


def test_review_rows_skip_the_plan_title_and_mark_warnings():
    rows = present.review_rows(PLAN, session=False)

    assert [label for label, _value, _warn in rows] == [
        "Session",
        "Snapshot",
        "Display manager",
        "Excluded",
        "Warning",
    ]
    assert rows[0][1] == "not present yet"
    assert rows[-1][2] is True
    assert rows[1][2] is False


def test_review_rows_without_a_session_leave_it_out():
    labels = [label for label, _value, _warn in present.review_rows(PLAN)]
    assert "Session" not in labels
    assert "Snapshot" in labels


def test_deck_meta_names_the_tier_and_install_state():
    assert present.deck_meta("recommended", installed=False) == "recommended tier"
    assert present.deck_meta("recommended", installed=True) == "recommended tier · installed"
