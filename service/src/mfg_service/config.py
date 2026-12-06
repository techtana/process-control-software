"""Service configuration, read from a TOML file plus environment variables.

Secrets never live in the file. Each comes from an environment variable, or
from a file named by ``<NAME>_FILE`` (how Docker and Kubernetes mount
secrets):

    MFG_SESSION_SECRET        signs session cookies (required, 32+ characters)
    MFG_OIDC_CLIENT_SECRET    the client secret registered with the identity
                              provider (required for OIDC sign-in)

Example: ``service/site.example.toml``.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

LOOPBACK = ("127.0.0.1", "localhost", "::1")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Dispatch:
    tool: str
    recipe: str
    every_seconds: float


@dataclass(frozen=True)
class AuthConfig:
    mode: str = "oidc"                      # "oidc" or "dev"
    issuer: str = ""
    client_id: str = ""
    client_secret: str = ""
    redirect_url: str = ""
    user_claim: str = "preferred_username"
    api_audience: str = ""                  # empty: bearer tokens are not accepted
    scopes: str = "openid profile email"


@dataclass(frozen=True)
class ServiceConfig:
    site_folder: Path
    master_data: Path | None = None
    equipment: str = "sim"                  # "sim", "assembly", "opcua" or "none"
    stations: tuple[Path, ...] = ()         # OPC UA station mapping files
    sim_seed: int = 0
    sim_options: Mapping[str, Any] = field(default_factory=dict)
    tick_seconds: float = 10.0
    dispatch: tuple[Dispatch, ...] = ()
    auth: AuthConfig = field(default_factory=AuthConfig)
    host: str = "127.0.0.1"
    port: int = 8000
    session_hours: float = 8.0
    secure_cookies: bool = True
    session_secret: str = ""

    def check(self) -> list[str]:
        """Problems that stop the service from starting safely."""
        problems = []
        if len(self.session_secret) < 32:
            problems.append("MFG_SESSION_SECRET must be set to at least 32 characters")
        a = self.auth
        if a.mode == "dev":
            if self.host not in LOOPBACK:
                problems.append("auth.mode = 'dev' is only allowed with server.host on "
                                "127.0.0.1; anyone could sign in as anyone")
        elif a.mode == "oidc":
            for name in ("issuer", "client_id", "redirect_url"):
                if not getattr(a, name):
                    problems.append(f"auth.{name} is required for OIDC sign-in")
            if not a.client_secret:
                problems.append("MFG_OIDC_CLIENT_SECRET must be set for OIDC sign-in")
            if a.issuer and not a.issuer.startswith("https://"):
                problems.append("auth.issuer must use https://")
        else:
            problems.append(f"auth.mode must be 'oidc' or 'dev', not {a.mode!r}")
        if self.equipment not in ("sim", "assembly", "opcua", "none"):
            problems.append(f"equipment.kind must be 'sim', 'assembly', 'opcua' or 'none', "
                            f"not {self.equipment!r}")
        if self.equipment == "assembly":
            problems += assembly_problems(self.sim_options, seed=self.sim_seed)
        if self.equipment == "opcua":
            if not self.stations:
                problems.append("equipment.stations must list at least one mapping file")
            problems += [f"station mapping {p} does not exist"
                         for p in self.stations if not p.exists()]
        if self.tick_seconds <= 0:
            problems.append("loop.tick_seconds must be positive")
        if self.master_data is not None and not self.master_data.exists():
            problems.append(f"site.master_data file {self.master_data} does not exist")
        return problems


#: Settings of ``[equipment]`` for the simulated assembly line that are not
#: line options: the account the supplier feed sends board data as.
ASSEMBLY_SERVICE_OPTIONS = {"feed_account": "ems-feed"}


def assembly_problems(options: Mapping[str, Any], *, seed: int = 0) -> list[str]:
    """Problems with the ``[equipment]`` settings of ``kind = "assembly"``
    (``seed`` is ``equipment.seed``)."""
    from mfg_sim.assembly import LINE_OPTIONS, SCENARIOS
    problems = []
    known = LINE_OPTIONS | {"scenario"} | set(ASSEMBLY_SERVICE_OPTIONS)
    unknown = sorted(set(options) - known)
    if unknown:
        problems.append(f"equipment settings {unknown} are not assembly line options; "
                        f"known: {sorted(known)}")
    scenario = options.get("scenario")
    if scenario is not None and (not isinstance(scenario, str) or scenario not in SCENARIOS):
        problems.append(f"equipment.scenario must be one of {sorted(SCENARIOS)}, "
                        f"not {scenario!r}")
    account = options.get("feed_account", ASSEMBLY_SERVICE_OPTIONS["feed_account"])
    if not isinstance(account, str) or not account:
        problems.append(f"equipment.feed_account must be an account ID, not {account!r}")
    if not problems:
        # Build the line once, so wrong values are refused here, not at start.
        from mfg_sim.assembly import build_assembly_line
        line_options = {k: v for k, v in options.items() if k not in ASSEMBLY_SERVICE_OPTIONS}
        try:
            build_assembly_line(seed=seed, **line_options)
        except (TypeError, ValueError, OverflowError) as exc:
            problems.append(f"equipment settings: {exc}")
    return problems


def secret(name: str, env: Mapping[str, str]) -> str:
    """A secret from ``name`` or from the file named by ``name_FILE``."""
    if env.get(name):
        return env[name]
    path = env.get(f"{name}_FILE")
    if path:
        try:
            return Path(path).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigError(f"cannot read {name}_FILE {path}: {exc}") from exc
    return ""


def load(path: str | os.PathLike, env: Mapping[str, str] | None = None) -> ServiceConfig:
    """Read a configuration file. Relative paths are relative to the file."""
    env = os.environ if env is None else env
    path = Path(path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    base = path.parent

    def rel(p):
        return None if p is None else (base / p).resolve()

    site = data.get("site", {})
    if "folder" not in site:
        raise ConfigError("site.folder is required")
    eq = data.get("equipment", {})
    loop = data.get("loop", {})
    auth = data.get("auth", {})
    server = data.get("server", {})
    known_sim = {"kind", "seed", "stations"}
    return ServiceConfig(
        site_folder=rel(site["folder"]),
        master_data=rel(site.get("master_data")),
        equipment=eq.get("kind", "sim"),
        stations=tuple(rel(p) for p in eq.get("stations", [])),
        sim_seed=int(eq.get("seed", 0)),
        sim_options={k: v for k, v in eq.items() if k not in known_sim},
        tick_seconds=float(loop.get("tick_seconds", 10)),
        dispatch=tuple(Dispatch(d["tool"], d["recipe"], float(d.get("every_seconds", 60)))
                       for d in loop.get("dispatch", [])),
        auth=AuthConfig(
            mode=auth.get("mode", "oidc"), issuer=auth.get("issuer", "").rstrip("/"),
            client_id=auth.get("client_id", ""),
            client_secret=secret("MFG_OIDC_CLIENT_SECRET", env),
            redirect_url=auth.get("redirect_url", ""),
            user_claim=auth.get("user_claim", "preferred_username"),
            api_audience=auth.get("api_audience", ""),
            scopes=auth.get("scopes", "openid profile email")),
        host=server.get("host", "127.0.0.1"),
        port=int(server.get("port", 8000)),
        session_hours=float(server.get("session_hours", 8)),
        secure_cookies=bool(server.get("secure_cookies", True)),
        session_secret=secret("MFG_SESSION_SECRET", env),
    )
