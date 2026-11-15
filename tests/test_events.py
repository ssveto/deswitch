from __future__ import annotations

from deswitch.core import events
from deswitch.core.events import Event, Progress, parse_line, parse_stream


def test_blank_lines_are_ignored():
    assert parse_line("") is None
    assert parse_line("   \n") is None


def test_a_json_object_with_an_event_is_parsed():
    event = parse_line('{"event": "pkg", "name": "dolphin", "current": 2, "total": 9}')
    assert event == Event("pkg", {"event": "pkg", "name": "dolphin", "current": 2, "total": 9})
    assert event.get("name") == "dolphin"


def test_plain_text_becomes_a_raw_event():
    event = parse_line("  warning: something happened  ")
    assert event is not None
    assert event.kind == events.RAW
    assert event.text == "warning: something happened"


def test_non_object_json_becomes_a_raw_event():
    for line in ("[1, 2, 3]", "null", '"text"', "42"):
        event = parse_line(line)
        assert event is not None, line
        assert event.kind == events.RAW, line
        assert event.text == line


def test_an_object_without_a_string_event_becomes_unknown():
    for line in ('{"foo": 1}', '{"event": 5}', '{"event": ""}'):
        event = parse_line(line)
        assert event is not None, line
        assert event.kind == events.UNKNOWN, line
        assert event.text == line


def test_parse_stream_skips_blank_lines():
    events_out = list(
        parse_stream(
            [
                "\n",
                '{"event": "phase", "name": "snapshot", "state": "start"}',
                "not json\n",
            ]
        )
    )
    assert [event.kind for event in events_out] == ["phase", events.RAW]


def full_stream() -> list[Event]:
    return [
        Event("plan", {"event": "plan", "state": "accepted", "packages": 23}),
        Event("phase", {"event": "phase", "name": "install", "state": "start", "total": 3}),
        Event("pkg", {"event": "pkg", "name": "dolphin", "current": 1, "total": 3}),
        Event("log", {"event": "log", "line": "downloading"}),
        Event("replacing", {"event": "replacing", "line": "foo with bar"}),
        Event("pkg", {"event": "pkg", "name": "kate", "current": 2, "total": 3}),
        Event("phase", {"event": "phase", "name": "install", "state": "ok"}),
        Event("done", {"event": "done", "exit": 0, "profile": "kde"}),
    ]


def test_progress_follows_a_whole_stream():
    progress = Progress()
    for event in full_stream():
        progress.apply(event)

    assert progress.plan_packages == 23
    assert progress.phase == "install"
    assert progress.phase_state == "ok"
    assert progress.current == 2
    assert progress.total == 3
    assert progress.package == "kate"
    assert progress.done is True
    assert progress.exit_code == 0
    assert progress.failed is False
    assert progress.log == ["downloading", "! foo with bar"]
    assert round(progress.percent, 1) == 66.7


def test_progress_starts_at_zero_and_clamps_percent():
    progress = Progress()
    assert progress.percent == 0.0

    progress.apply(Event("pkg", {"current": 5, "total": 2}))
    assert progress.percent == 100.0

    progress.apply(Event("pkg", {"current": -1, "total": 2}))
    assert progress.percent == 0.0


def test_errors_and_a_nonzero_exit_mark_failure():
    progress = Progress()
    progress.apply(Event("error", {"code": "pacman_failed", "detail": "boom"}))
    assert progress.errors == ["pacman_failed: boom"]
    assert progress.failed is True

    clean = Progress()
    clean.apply(Event("done", {"exit": 2}))
    assert clean.failed is True
    assert clean.exit_code == 2


def test_a_done_event_without_an_exit_code_is_not_a_failure():
    progress = Progress()
    progress.apply(Event("done", {}))
    assert progress.done is True
    assert progress.exit_code is None
    assert progress.failed is False


def test_event_fields_of_the_wrong_type_are_ignored():
    progress = Progress()
    progress.apply(Event("phase", {"name": 1, "state": None}))
    progress.apply(Event("pkg", {"current": "2", "total": True, "name": 5}))
    progress.apply(Event("log", {"line": 5}))
    progress.apply(Event("error", {"code": 1, "detail": None}))
    progress.apply(Event("done", {"exit": "0"}))

    assert progress.phase == ""
    assert progress.current == 0
    assert progress.package is None
    assert progress.log == []
    assert progress.errors == ["1:"]
    assert progress.exit_code is None


def test_unknown_events_do_not_change_progress():
    progress = Progress()
    progress.apply(Event("surprise", {"anything": True}))
    progress.apply(Event(events.RAW, {"line": "text"}))
    assert progress == Progress()


def test_the_log_tail_is_bounded():
    progress = Progress()
    for index in range(events.LOG_TAIL + 10):
        progress.apply(Event("log", {"line": f"line {index}"}))
    assert len(progress.log) == events.LOG_TAIL
    assert progress.log[0] == "line 10"
    assert progress.log[-1] == f"line {events.LOG_TAIL + 9}"
