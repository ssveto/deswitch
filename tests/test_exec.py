import subprocess

from deswitch.helper.exec import SubprocessExecutor


class FakeStream(list):
    def close(self):
        pass


class FakeProcess:
    def __init__(self, lines):
        self.stdout = FakeStream(lines)

    def wait(self):
        return 0


def test_subprocess_executor_forces_locale_and_closed_stdin(monkeypatch):
    captured = {}

    def fake_popen(argv, **kwargs):
        captured["argv"] = list(argv)
        captured["kwargs"] = kwargs
        return FakeProcess(["one\n", "two\n"])

    monkeypatch.setattr("deswitch.helper.exec.subprocess.Popen", fake_popen)
    lines: list[str] = []

    assert SubprocessExecutor().run(["pacman", "-Q"], lines.append) == 0

    assert captured["argv"] == ["pacman", "-Q"]
    assert captured["kwargs"]["env"]["LC_ALL"] == "C"
    assert captured["kwargs"]["env"]["LANG"] == "C"
    assert captured["kwargs"]["stdin"] is subprocess.DEVNULL
    assert lines == ["one", "two"]
