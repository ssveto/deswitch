"""The plan artifact: everything the user approves, resolved before root is asked for.

The helper executes this and makes no decisions. In particular ``packages`` holds
concrete names resolved by the backend (``pacman -Sp --needed`` or an apt
simulation), never group names, so what was shown in the confirmation is exactly
what runs. ``package_manager`` names the backend that produced those names.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping
from datetime import UTC, datetime

from deswitch.core.detect import System
from deswitch.core.dm import DmDecision
from deswitch.core.dm import decide as decide_dm
from deswitch.core.pkg.base import KNOWN_BACKENDS, PackageManager
from deswitch.core.profiles import TIERS, Profile
from deswitch.core.validation import PACKAGE_RE, PROFILE_RE, UNIT_NAME_RE

PLAN_VERSION = 1


class PlanError(Exception):
    """A plan is malformed or cannot be built."""


@dataclasses.dataclass(frozen=True)
class SnapshotPlan:
    requested: bool = False
    tool: str | None = None
    config: str | None = None


@dataclasses.dataclass(frozen=True)
class DisplayManagerPlan:
    existing: str | None = None
    enable: str | None = None  # never set when ``existing`` is set
    action: str = "keep"  # keep | enable | install | none
    reason: str = ""


@dataclasses.dataclass(frozen=True)
class Plan:
    profile: str
    tier: str
    packages: tuple[str, ...] = ()
    previously_present: tuple[str, ...] = ()
    excluded: tuple[str, ...] = ()
    download_bytes: int = 0
    snapshot: SnapshotPlan = dataclasses.field(default_factory=SnapshotPlan)
    display_manager: DisplayManagerPlan = dataclasses.field(default_factory=DisplayManagerPlan)
    warnings: tuple[str, ...] = ()
    created_at: str = ""
    package_manager: str = "arch"

    @property
    def is_noop(self) -> bool:
        return not self.packages and not self.display_manager.enable

    def to_json(self) -> dict[str, object]:
        return {
            "plan_version": PLAN_VERSION,
            "profile": self.profile,
            "tier": self.tier,
            "package_manager": self.package_manager,
            "packages": list(self.packages),
            "previously_present": list(self.previously_present),
            "excluded": list(self.excluded),
            "download_bytes": self.download_bytes,
            "snapshot": dataclasses.asdict(self.snapshot),
            "display_manager": dataclasses.asdict(self.display_manager),
            "warnings": list(self.warnings),
            "created_at": self.created_at,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, object] | None) -> Plan:
        if not isinstance(data, Mapping):
            raise PlanError("plan must be a JSON object")
        version = data.get("plan_version")
        if version != PLAN_VERSION:
            raise PlanError(f"unsupported plan_version {version!r} (expected {PLAN_VERSION})")

        def strings(key: str) -> tuple[str, ...]:
            value = data.get(key, [])
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise PlanError(f"plan field {key!r} must be a list of strings")
            return tuple(value)

        def packages(key: str) -> tuple[str, ...]:
            names = strings(key)
            for name in names:
                if not PACKAGE_RE.match(name):
                    raise PlanError(f"invalid package name {name!r} in {key!r}")
            return names

        profile = data.get("profile")
        if not isinstance(profile, str) or not PROFILE_RE.match(profile):
            raise PlanError("plan field 'profile' must match ^[a-z0-9][a-z0-9-]*$")
        tier = data.get("tier")
        if tier not in TIERS:
            raise PlanError(f"plan field 'tier' must be one of {', '.join(TIERS)}")
        package_manager = data.get("package_manager", "arch")
        if not isinstance(package_manager, str) or package_manager not in KNOWN_BACKENDS:
            raise PlanError(
                f"plan field 'package_manager' must be one of {', '.join(KNOWN_BACKENDS)}"
            )

        download_bytes = data.get("download_bytes", 0)
        if not isinstance(download_bytes, int) or isinstance(download_bytes, bool):
            raise PlanError("plan field 'download_bytes' must be an integer")

        snapshot = _sub(SnapshotPlan, data.get("snapshot"))
        if snapshot.tool is not None and (
            not isinstance(snapshot.tool, str)
            or snapshot.tool not in ("snapper", "timeshift")
        ):
            raise PlanError(f"invalid snapshot tool {snapshot.tool!r}")
        if snapshot.config is not None and (
            not isinstance(snapshot.config, str)
            or not re.match(r"^[A-Za-z0-9._-]+$", snapshot.config)
        ):
            raise PlanError(f"invalid snapshot config {snapshot.config!r}")

        display_manager = _sub(DisplayManagerPlan, data.get("display_manager"))
        for field in (display_manager.existing, display_manager.enable):
            if field is not None and (
                not isinstance(field, str) or not UNIT_NAME_RE.match(field)
            ):
                raise PlanError(f"invalid display manager {field!r}")
        if display_manager.existing is not None and display_manager.enable is not None:
            raise PlanError("plan cannot both keep and enable a display manager")
        if display_manager.action not in ("keep", "enable", "install", "none"):
            raise PlanError(f"invalid display-manager action {display_manager.action!r}")
        if not isinstance(display_manager.reason, str):
            raise PlanError("display-manager reason must be a string")

        return cls(
            profile=profile,
            tier=tier,
            packages=packages("packages"),
            previously_present=packages("previously_present"),
            excluded=packages("excluded"),
            download_bytes=download_bytes,
            snapshot=snapshot,
            display_manager=display_manager,
            warnings=strings("warnings"),
            created_at=str(data.get("created_at", "")),
            package_manager=package_manager,
        )


def _sub(cls, raw: object):
    if not isinstance(raw, Mapping):
        return cls()
    allowed = {field.name for field in dataclasses.fields(cls)}
    values = {
        key: value
        for key, value in raw.items()
        if key in allowed and (value is None or isinstance(value, (str, bool)))
    }
    if cls is SnapshotPlan and "requested" in values:
        values["requested"] = bool(values["requested"])
    return cls(**values)


def _snapshot_plan(system: System) -> SnapshotPlan:
    if system.root_fs != "btrfs":
        return SnapshotPlan()
    if "snapper" in system.snapshot_tools:
        return SnapshotPlan(requested=True, tool="snapper", config="root")
    if "timeshift" in system.snapshot_tools:
        return SnapshotPlan(requested=True, tool="timeshift")
    return SnapshotPlan()


def expand_groups(
    seeds: tuple[str, ...] | list[str],
    groups: Mapping[str, tuple[str, ...]],
) -> tuple[str, ...]:
    """Expand group seeds into concrete package names, preserving order.

    A name that is not a group is treated as a package. This is what makes it
    possible to install ``plasma`` while dropping ``sddm-kcm``: pacman's own
    ``--ignore`` does not filter group members.
    """
    expanded: list[str] = []
    for name in seeds:
        members = groups.get(name)
        if members is None:
            expanded.append(name)
        else:
            expanded.extend(members)
    return tuple(dict.fromkeys(expanded))


def _display_manager_plan(system: System, decision: DmDecision) -> DisplayManagerPlan:
    return DisplayManagerPlan(
        existing=system.display_manager,
        enable=decision.enable,
        action=decision.action,
        reason=decision.reason,
    )


def _plan_warnings(profile: Profile, system: System, backend: str) -> tuple[str, ...]:
    warnings: list[str] = []
    compositor = not profile.display_managers
    provides_polkit = any("polkit" in name for name in profile.all_packages(backend))
    if compositor and system.polkit_agent is None and not provides_polkit:
        warnings.append(
            "no polkit agent detected; graphical authentication will fail until one "
            "is installed (for example hyprpolkitagent or polkit-gnome)"
        )
    if system.display_manager_broken:
        warnings.append(
            f"display-manager.service is a broken symlink ({system.display_manager}); "
            "it is kept as-is but will not start"
        )
    return tuple(warnings)


def build_plan(
    profile: Profile,
    tier: str,
    system: System,
    package_manager: PackageManager,
    *,
    dm_request: str = "auto",
    now: datetime | None = None,
) -> Plan:
    requested = profile.packages_for(tier, package_manager.id)
    expanded = expand_groups(requested, package_manager.groups())
    decision = decide_dm(profile, system, package_manager, request=dm_request)
    selected = tuple(
        dict.fromkeys(
            name
            for name in (*expanded, *decision.install)
            if name not in decision.exclude
        )
    )
    resolved = package_manager.resolve(selected)
    if resolved.unknown or resolved.error:
        detail = resolved.error or "unknown package(s): " + ", ".join(resolved.unknown)
        raise PlanError(f"cannot resolve: {detail}")
    leaked = tuple(sorted(set(resolved.packages) & decision.exclude))
    if leaked:
        raise PlanError(
            "cannot exclude foreign display-manager package(s) required as dependencies: "
            + ", ".join(leaked)
        )
    stamp = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    excluded = tuple(sorted(set(expanded) & set(decision.exclude)))
    return Plan(
        profile=profile.id,
        tier=tier,
        packages=resolved.packages,
        previously_present=tuple(sorted(package_manager.installed(expanded))),
        excluded=excluded,
        download_bytes=resolved.download_bytes,
        snapshot=_snapshot_plan(system),
        display_manager=_display_manager_plan(system, decision),
        warnings=_plan_warnings(profile, system, package_manager.id),
        created_at=stamp,
        package_manager=package_manager.id,
    )
