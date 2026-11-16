import pytest

from deswitch.core import profiles
from deswitch.core.profiles import ProfileError

EXPECTED_IDS = {
    "kde",
    "gnome",
    "hyprland",
    "niri",
    "xfce",
    "lxqt",
    "cinnamon",
    "sway",
}


def test_all_profiles_load():
    loaded = profiles.load_all()
    assert set(loaded) == EXPECTED_IDS


def test_every_profile_has_a_single_line_description():
    for profile in profiles.load_all().values():
        assert profile.description, profile.id
        assert "\n" not in profile.description


def test_tokens_are_xdg_current_desktop_values():
    loaded = profiles.load_all()
    assert loaded["kde"].desktop_token == "KDE"
    assert loaded["gnome"].desktop_token == "GNOME"
    assert loaded["hyprland"].desktop_token == "Hyprland"
    assert loaded["niri"].desktop_token == "niri"
    assert loaded["xfce"].desktop_token == "XFCE"
    assert loaded["lxqt"].desktop_token == "LXQt"
    assert loaded["cinnamon"].desktop_token == "X-Cinnamon"
    assert loaded["sway"].desktop_token == "sway"


def test_tiers_are_cumulative():
    kde = profiles.load("kde")
    core = kde.packages_for("core")
    recommended = kde.packages_for("recommended")
    full = kde.packages_for("full")
    assert set(core) < set(recommended) < set(full)
    assert "plasma-desktop" in core
    assert "dolphin" in recommended and "dolphin" not in core
    assert "kde-applications" in full


def test_no_duplicate_packages_within_a_tier():
    for profile in profiles.load_all().values():
        for backend, tiers in profile.packages.items():
            for tier in ("core", "recommended", "full"):
                names = tiers[tier]
                assert len(names) == len(set(names)), f"{profile.id}:{backend}:{tier}"


def test_every_backend_has_all_three_tiers():
    for profile in profiles.load_all().values():
        assert profile.backends
        for backend in profile.backends:
            for tier in ("core", "recommended", "full"):
                assert profile.packages_for(tier, backend)


def test_missing_backend_is_an_explicit_error():
    with pytest.raises(ProfileError, match="no package list for backend"):
        profiles.load("hyprland").packages_for("core", "apt")


def test_unknown_tier_rejected():
    with pytest.raises(ValueError):
        profiles.load("kde").packages_for("everything")


def test_unknown_profile_rejected():
    with pytest.raises(ProfileError, match="unknown profile"):
        profiles.load("i3")


def test_parse_rejects_missing_packages():
    raw = {"profile": {"id": "x", "name": "X", "desktop_token": "X"}}
    with pytest.raises(ProfileError, match="packages"):
        profiles.parse(raw)


def test_parse_rejects_empty_tier():
    raw = {
        "profile": {"id": "x", "name": "X", "desktop_token": "X"},
        "packages": {"arch": {"core": ["a"], "recommended": [], "full": ["b"]}},
    }
    with pytest.raises(ProfileError, match="packages.arch.recommended"):
        profiles.parse(raw)


def test_app_defaults_are_parsed():
    gnome = profiles.load("gnome")
    assert gnome.apps.defaults["inode/directory"] == "org.gnome.Nautilus.desktop"
    assert gnome.apps.categories == ("GNOME",)


def test_compositor_profiles_own_no_entries():
    assert profiles.load("hyprland").apps.owns == ()
    assert profiles.load("niri").apps.owns == ()
    assert profiles.load("sway").apps.owns == ()


class FakeEntry:
    def __init__(self, name: str, text: str) -> None:
        self.name = name
        self._text = text

    def read_text(self, encoding: str = "utf-8") -> str:
        assert encoding == "utf-8"
        return self._text


class FakeRoot:
    def __init__(self, entries: dict[str, str]) -> None:
        self._entries = {name: FakeEntry(name, text) for name, text in entries.items()}

    def iterdir(self):
        return list(self._entries.values())

    def joinpath(self, name: str) -> FakeEntry:
        return self._entries[name]


def test_malformed_toml_is_wrapped_in_profile_error(monkeypatch):
    monkeypatch.setattr(
        profiles.resources,
        "files",
        lambda _package: FakeRoot({"bad.toml": "[profile\nid = 'x'"}),
    )
    with pytest.raises(ProfileError, match="bad.toml"):
        profiles.load_all()


def base_profile() -> dict:
    return {
        "profile": {
            "id": "x",
            "name": "X",
            "desktop_token": "X",
            "description": "A test profile.",
            "session_files": ["/usr/share/wayland-sessions/x.desktop"],
            "display_managers": ["sddm"],
        },
        "packages": {"arch": {"core": ["a"], "recommended": ["b"], "full": ["c"]}},
        "apps": {"owns": ["x.desktop"], "categories": [], "defaults": {}},
    }


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("profile", "id"), "X", "profile id"),
        (("profile", "desktop_token"), "-X", "desktop_token"),
        (("profile", "session_files"), ["relative/x.desktop"], "session file"),
        (("profile", "display_managers"), ["SDDM"], "display manager"),
        (("profile", "description"), 5, "description"),
        (("profile", "description"), "two\nlines", "single line"),
        (("profile", "description"), "x" * 161, "160"),
        (("apps", "owns"), ["sub/x.desktop"], "flat"),
        (("apps", "defaults"), {"textplain": "x.desktop"}, "apps.defaults"),
        (("apps", "defaults"), {"text/plain": "x"}, "apps.defaults"),
        (("packages", "arch", "core"), ["bad name"], "invalid name"),
        (("packages", "arch", "recommended"), ["a"], "cumulative"),
        (("packages", "Arch"), {"core": ["a"], "recommended": ["b"], "full": ["c"]}, "backend"),
        (("packages", "arch"), {"core": ["a"]}, "packages.arch.recommended"),
    ],
)
def test_parse_rejects_invalid_bundled_data(path, value, message):
    raw = base_profile()
    section = raw
    for key in path[:-1]:
        section = section[key]
    section[path[-1]] = value
    with pytest.raises(ProfileError, match=message):
        profiles.parse(raw, "x.toml")


def test_parse_accepts_the_valid_base_profile():
    parsed = profiles.parse(base_profile(), "x.toml")
    assert parsed.id == "x"
    assert parsed.backends == ("arch",)
    assert parsed.apps.owns == ("x.desktop",)

