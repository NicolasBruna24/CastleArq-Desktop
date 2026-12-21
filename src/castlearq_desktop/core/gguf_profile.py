# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Public GGUF/Vulkan chat profile: persistence, discovery, and validation.

This module implements the public configuration route for the general
observed-Vulkan GGUF chat that Core 0.10.0 exposes through
``serve --observed-vulkan-chat``. It is deliberately free of Qt so the
policy can be tested without a GUI:

* :class:`GgufVulkanProfile` is the persisted record (runtime executable and
  plugin SHA-256, Vulkan device, PCI BDF, ICD path, activation state).
* :class:`GgufProfileStore` persists it as a single JSON file under the
  existing XDG configuration convention (same directory family as the
  conversation store's XDG convention, under ``XDG_CONFIG_HOME``).
* :func:`discover` projects a Core ``runtime`` probe payload (plus an
  optional ``detect`` payload) into unambiguous technical facts.
* :func:`validate_profile` fails closed: a saved profile only becomes an
  :class:`~castlearq_desktop.core.lifecycle_manager.ObservedLlamaServer`
  when every recorded fact still holds on disk (existence, provenance, and
  unchanged SHA-256). Nothing is ever re-hashed into the record
  automatically.

The device fingerprint used by the chat session is never computed here: it
is published by Core through ``GET /v1/artifacts`` and consumed by the chat
client. This module never touches model admission or registry state.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

from castlearq_desktop.core.lifecycle_manager import ObservedLlamaServer

__all__ = [
    "GgufProfileStore",
    "GgufProfileStoreError",
    "GgufVulkanProfile",
    "GgufDeviceFact",
    "GgufDiscovery",
    "PLUGIN_NAME",
    "SERVER_NAME",
    "build_observed_server",
    "build_profile",
    "discover",
    "discover_system_icds",
    "resolve_saved_profile",
    "sha256_file",
    "validate_profile",
]

PROFILE_SCHEMA = "castlearq.desktop.gguf-vulkan-profile"
PROFILE_VERSION = 1
PLUGIN_NAME = "libggml-vulkan.so"
SERVER_NAME = "llama-server"

_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_DEVICE_RE = re.compile(r"Vulkan[0-9]+")
_BDF_RE = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]")
_ICD_DIRS = ("/usr/share/vulkan/icd.d", "/etc/vulkan/icd.d")


class GgufProfileStoreError(Exception):
    """Raised when the persisted profile cannot be read safely."""


def sha256_file(path: str) -> str:
    """Return the lowercase SHA-256 digest of the file at *path*."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class GgufVulkanProfile:
    """The validated public GGUF/Vulkan chat profile record."""

    server_executable: str
    server_sha256: str
    plugin_sha256: str
    device: str
    pci_bdf: str
    icd_path: str
    runtime_dir: str
    enabled: bool = False

    def to_dict(self) -> dict:
        return {
            "schema": PROFILE_SCHEMA,
            "version": PROFILE_VERSION,
            "server_executable": self.server_executable,
            "server_sha256": self.server_sha256,
            "plugin_sha256": self.plugin_sha256,
            "device": self.device,
            "pci_bdf": self.pci_bdf,
            "icd_path": self.icd_path,
            "runtime_dir": self.runtime_dir,
            "enabled": bool(self.enabled),
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "GgufVulkanProfile":
        if not isinstance(document, Mapping):
            raise GgufProfileStoreError("El perfil guardado no es un registro válido.")
        if document.get("schema") != PROFILE_SCHEMA or document.get("version") != PROFILE_VERSION:
            raise GgufProfileStoreError("El perfil guardado no corresponde a este formato.")
        required = (
            "server_executable", "server_sha256", "plugin_sha256",
            "device", "pci_bdf", "icd_path", "runtime_dir",
        )
        if type(document.get("enabled", False)) is not bool:
            raise GgufProfileStoreError("El estado de activación de Vulkan no es válido.")
        values = {}
        for key in required:
            value = document.get(key)
            if not isinstance(value, str) or not value:
                raise GgufProfileStoreError(f"El perfil guardado carece del campo '{key}'.")
            values[key] = value
        return cls(
            server_executable=values["server_executable"],
            server_sha256=values["server_sha256"].lower(),
            plugin_sha256=values["plugin_sha256"].lower(),
            device=values["device"],
            pci_bdf=values["pci_bdf"].lower(),
            icd_path=values["icd_path"],
            runtime_dir=values["runtime_dir"],
            enabled=bool(document.get("enabled", False)),
        )

    def with_enabled(self, enabled: bool) -> "GgufVulkanProfile":
        return GgufVulkanProfile(
            self.server_executable, self.server_sha256, self.plugin_sha256,
            self.device, self.pci_bdf, self.icd_path, self.runtime_dir, bool(enabled),
        )


class GgufProfileStore:
    """Persist a single public GGUF/Vulkan profile under the XDG conventions.

The file lives at ``$XDG_CONFIG_HOME/castlearq-desktop/gguf-vulkan-profile.json``
(fallback ``~/.config``), mirroring the XDG convention already used by the
conversation store. Writes are atomic (temporary file plus rename) and a
missing file simply means "not configured".
"""

    FILE_NAME = "gguf-vulkan-profile.json"

    @classmethod
    def for_desktop(cls, directory: Optional[str] = None) -> "GgufProfileStore":
        if directory is not None:
            return cls(directory)
        config_home = Path(os.environ.get("XDG_CONFIG_HOME") or "")
        if not config_home.is_absolute():
            config_home = Path.home() / ".config"
        return cls(str(config_home / "castlearq-desktop"))

    def __init__(self, directory: str) -> None:
        self._directory = directory

    @property
    def directory(self) -> str:
        return self._directory

    @property
    def path(self) -> str:
        return os.path.join(self._directory, self.FILE_NAME)

    def load(self) -> Optional[GgufVulkanProfile]:
        """Return the saved profile, ``None`` when unconfigured.

        A corrupt or foreign document raises :class:`GgufProfileStoreError`;
        callers must treat that as "profile unavailable" (fail closed) and
        never overwrite it silently.
        """
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                document = json.load(handle)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            raise GgufProfileStoreError(
                f"No se pudo leer la configuración del chat GGUF: {error}"
            ) from error
        return GgufVulkanProfile.from_dict(document)

    def save(self, profile: GgufVulkanProfile) -> None:
        """Atomically persist *profile* as the single configured record."""
        directory = self._directory
        os.makedirs(directory, mode=0o700, exist_ok=True)
        handle_fd, temporary = tempfile.mkstemp(
            dir=directory, prefix=".gguf-vulkan-profile-", suffix=".tmp"
        )
        try:
            with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
                json.dump(profile.to_dict(), handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    def clear(self) -> None:
        """Forget the configured profile (back to unconfigured)."""
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass


@dataclass(frozen=True)
class GgufDeviceFact:
    """One Vulkan device reported by the resolved runtime, with PCI facts."""

    identifier: str
    name: Optional[str]
    memory_total_mib: Optional[int]
    pci_bdf: Optional[str]
    #: ``"runtime"`` when the runtime itself reported the BDF,
    #: ``"system"`` when an unambiguous single-GPU correlation provided it.
    pci_source: Optional[str]
    #: Whether the runtime reported a sysfs-verified identity.
    pci_verified: bool

    @property
    def label(self) -> str:
        facts = " · ".join(filter(None, (self.identifier, self.name)))
        if self.memory_total_mib is not None:
            facts += f" · {self.memory_total_mib} MiB totales informados por el runtime"
        return facts


@dataclass(frozen=True)
class GgufDiscovery:
    """Technical facts gathered from Core probes for the public profile."""

    available: bool
    version: Optional[str]
    runtime_dir: Optional[str]
    server_path: Optional[str]
    plugin_path: Optional[str]
    devices: tuple = ()
    icd_candidates: tuple = ()
    issues: tuple = ()


def _observed_value(field_value: Any) -> Optional[str]:
    """Read an observation envelope (``{"status": "known", "value": ...}``)."""
    if isinstance(field_value, Mapping) and field_value.get("status") == "known":
        value = field_value.get("value")
        if isinstance(value, str) and value:
            return value
    return None


def _records(payload: Optional[Mapping], key: str) -> list:
    values = (payload or {}).get(key)
    return [item for item in values if isinstance(item, Mapping)] if isinstance(values, list) else []


def discover_system_icds(dirs: Iterable[str] = _ICD_DIRS) -> tuple:
    """Enumerate existing system Vulkan ICD manifests, deterministically."""
    found: list[str] = []
    for directory in dirs:
        try:
            entries = sorted(os.listdir(directory))
        except OSError:
            continue
        for name in entries:
            if not name.endswith(".json"):
                continue
            candidate = os.path.join(directory, name)
            if os.path.isfile(candidate) and candidate not in found:
                found.append(candidate)
    return tuple(found)


def discover(
    runtime_payload: Optional[Mapping],
    detection_payload: Optional[Mapping] = None,
    *,
    icd_dirs: Iterable[str] = _ICD_DIRS,
) -> GgufDiscovery:
    """Project Core probe payloads into unambiguous public-profile facts.

Only what the probes state deterministically is reported. Ambiguous PCI
correlations yield no BDF and an explicit issue; nothing is guessed.
    """
    issues: list[str] = []
    runtime = (runtime_payload or {}).get("runtime") if isinstance(runtime_payload, Mapping) else None
    runtime = runtime if isinstance(runtime, Mapping) else {}
    availability = runtime.get("availability")
    executable = _observed_value(runtime.get("executable_path"))
    version = _observed_value(runtime.get("version"))
    if runtime_payload is None:
        issues.append("No se pudo consultar el runtime de Core.")
        return GgufDiscovery(
            False, version, None, None, None, (), discover_system_icds(icd_dirs),
            tuple(issues),
        )
    elif availability != "available" or executable is None:
        issues.append("Core no resolvió un ejecutable llama.cpp disponible.")
        return GgufDiscovery(False, version, None, None, None, (), discover_system_icds(icd_dirs), tuple(issues))

    runtime_dir = os.path.dirname(executable)
    server_path = os.path.join(runtime_dir, SERVER_NAME)
    plugin_path = os.path.join(runtime_dir, PLUGIN_NAME)
    if not os.path.isfile(server_path) or not os.access(server_path, os.X_OK):
        issues.append("El runtime instalado no incluye un ejecutable llama-server utilizable.")
    if not os.path.isfile(plugin_path):
        issues.append(f"El runtime instalado no incluye el plugin {PLUGIN_NAME}.")

    devices: list[GgufDeviceFact] = []
    for item in _records(runtime_payload, "devices"):
        identifier = item.get("identifier")
        if not isinstance(identifier, str) or not _DEVICE_RE.fullmatch(identifier):
            continue
        if item.get("backend") != "Vulkan":
            continue
        identity = item.get("physical_identity") if isinstance(item.get("physical_identity"), Mapping) else {}
        bdf = identity.get("pci_bdf")
        bdf = bdf.lower() if isinstance(bdf, str) and _BDF_RE.fullmatch(bdf.lower()) else None
        total = item.get("memory_total_mib")
        devices.append(GgufDeviceFact(
            identifier=identifier,
            name=item.get("name") if isinstance(item.get("name"), str) else None,
            memory_total_mib=total if type(total) is int else None,
            pci_bdf=bdf,
            pci_source="runtime" if bdf else None,
            pci_verified=identity.get("status") == "verified",
        ))

    # Unambiguous fallback: a single Vulkan device plus a single PCI GPU lets
    # the system report supply the candidate BDF. Any other combination stays
    # unknown and is reported, never guessed.
    if any(device.pci_bdf is None for device in devices):
        addresses = tuple(
            address for address in (
                _observed_value(gpu.get("pci_address")) for gpu in _records(detection_payload, "gpus")
            ) if address and _BDF_RE.fullmatch(address.lower())
        )
        unresolved = [device for device in devices if device.pci_bdf is None]
        if len(devices) == 1 and len(addresses) == 1 and len(unresolved) == 1:
            device = devices[0]
            devices = [GgufDeviceFact(
                device.identifier, device.name, device.memory_total_mib,
                addresses[0].lower(), "system", False,
            )]
        elif unresolved:
            issues.append(
                "La identidad PCI de algún dispositivo Vulkan no pudo determinarse "
                "de manera inequívoca."
            )

    if not devices:
        status = (runtime_payload or {}).get("device_enumeration_status") if isinstance(runtime_payload, Mapping) else None
        issues.append(
            "El ejecutable resuelto no enumeró dispositivos Vulkan."
            if status == "no_devices" else
            "No se enumeraron dispositivos Vulkan con el runtime resuelto."
        )

    icd_candidates = discover_system_icds(icd_dirs)
    if not icd_candidates:
        issues.append("No se encontró ningún manifiesto ICD Vulkan en el sistema.")

    return GgufDiscovery(
        available=True, version=version, runtime_dir=runtime_dir,
        server_path=server_path if os.path.isfile(server_path) else None,
        plugin_path=plugin_path if os.path.isfile(plugin_path) else None,
        devices=tuple(devices), icd_candidates=icd_candidates, issues=tuple(issues),
    )


def build_profile(
    discovery: GgufDiscovery,
    *,
    device: Optional[str],
    icd_path: Optional[str],
    hash_file: Callable[[str], str] = sha256_file,
) -> tuple:
    """Build and check a profile record from explicit user selections.

Returns ``(profile, issues)``. The record is only produced when the
selections are unambiguous and both digests were just computed from the
installed files, tying the hashes to the installer-provided runtime.
"""
    issues = list(discovery.issues)
    if discovery.server_path is None or discovery.plugin_path is None or discovery.runtime_dir is None:
        return None, tuple(issues) or ("Facts de runtime incompletos.",)
    selected = [item for item in discovery.devices if item.identifier == device]
    if not selected:
        issues.append("Selecciona un dispositivo Vulkan enumerable por el runtime.")
    if not icd_path or icd_path not in discovery.icd_candidates:
        issues.append("Selecciona un manifiesto ICD Vulkan válido del sistema.")
    if issues:
        return None, tuple(issues)
    chosen = selected[0]
    if chosen.pci_bdf is None:
        issues.append("El dispositivo seleccionado no tiene una identidad PCI determinada.")
        return None, tuple(issues)
    try:
        server_sha = hash_file(discovery.server_path)
        plugin_sha = hash_file(discovery.plugin_path)
    except OSError as error:
        issues.append(f"No se pudieron calcular los SHA-256 del runtime: {error}")
        return None, tuple(issues)
    if not (_SHA256_RE.fullmatch(server_sha) and _SHA256_RE.fullmatch(plugin_sha)):
        issues.append("Los SHA-256 calculados del runtime no son válidos.")
        return None, tuple(issues)
    return GgufVulkanProfile(
        server_executable=discovery.server_path,
        server_sha256=server_sha,
        plugin_sha256=plugin_sha,
        device=chosen.identifier,
        pci_bdf=chosen.pci_bdf,
        icd_path=icd_path,
        runtime_dir=discovery.runtime_dir,
    ), ()


def validate_profile(
    profile: GgufVulkanProfile,
    *,
    hash_file: Callable[[str], str] = sha256_file,
) -> tuple:
    """Fail-closed revalidation of a saved profile against the filesystem.

Returns ``(issues)``. Existence, provenance (the executable must still live
in the recorded runtime directory), format, and unchanged SHA-256 are all
required. A mismatch never updates the record: the profile stays rejected
until the user repairs or re-creates it explicitly.
"""
    issues: list[str] = []
    executable = profile.server_executable
    from castlearq_desktop.core import deb_transport
    if deb_transport.enabled():
        runtime = os.path.dirname(os.environ["CASTLEARQ_LLAMA_RUNTIME"])
        if executable != os.path.join(runtime, SERVER_NAME) or profile.runtime_dir != runtime:
            return ("El motor no pertenece al paquete DEB instalado.",)
        if (os.path.dirname(profile.icd_path) not in _ICD_DIRS
                or not os.path.basename(profile.icd_path).startswith("intel")
                or not profile.icd_path.endswith(".json")
                or os.path.realpath(profile.icd_path) != profile.icd_path):
            return ("El manifiesto debe ser el ICD Intel del sistema.",)
    if not os.path.isabs(executable) or not os.path.isfile(executable) or not os.access(executable, os.X_OK):
        issues.append("El ejecutable llama-server configurado ya no existe o no es ejecutable.")
    if os.path.dirname(executable) != profile.runtime_dir:
        issues.append("El ejecutable configurado ya no pertenece al runtime instalado registrado.")
    plugin = os.path.join(profile.runtime_dir, PLUGIN_NAME)
    if not os.path.isfile(plugin):
        issues.append(f"El plugin {PLUGIN_NAME} del runtime registrado ya no existe.")
    if not os.path.isabs(profile.icd_path) or not os.path.isfile(profile.icd_path):
        issues.append("El manifiesto ICD configurado ya no existe.")
    if not _SHA256_RE.fullmatch(profile.server_sha256) or not _SHA256_RE.fullmatch(profile.plugin_sha256):
        issues.append("Los SHA-256 registrados en el perfil no son válidos.")
    if not _DEVICE_RE.fullmatch(profile.device):
        issues.append("El identificador de dispositivo Vulkan registrado no es válido.")
    if not _BDF_RE.fullmatch(profile.pci_bdf):
        issues.append("La identidad PCI registrada no es válida.")
    if issues:
        return tuple(issues)
    try:
        current_server = hash_file(executable)
        current_plugin = hash_file(plugin)
    except OSError as error:
        issues.append(f"No se pudieron verificar los SHA-256 del runtime: {error}")
        return tuple(issues)
    if current_server != profile.server_sha256:
        issues.append(
            "El SHA-256 del ejecutable llama-server cambió respecto del registro. "
            "No se acepta la nueva identidad automáticamente."
        )
    if current_plugin != profile.plugin_sha256:
        issues.append(
            f"El SHA-256 del plugin {PLUGIN_NAME} cambió respecto del registro. "
            "No se acepta la nueva identidad automáticamente."
        )
    return tuple(issues)


def build_observed_server(profile: GgufVulkanProfile) -> ObservedLlamaServer:
    """Project a validated record onto Core's observed-launch contract.

The result is exactly the general non-SSE profile: no pinned content id, no
pilot streaming, and the Vulkan target tuple Core's ``serve`` validates.
"""
    return ObservedLlamaServer(
        executable=profile.server_executable,
        sha256=profile.server_sha256,
        content_id=None,
        vulkan=(profile.device, profile.pci_bdf, profile.icd_path, profile.plugin_sha256),
        streaming=False,
        general_gguf=True,
    )


def resolve_saved_profile(
    profile: Optional[GgufVulkanProfile],
    *,
    hash_file: Callable[[str], str] = sha256_file,
) -> tuple:
    """Resolve the persisted record for Core launch at composition time.

Returns ``(observed_server, issues)``. An unconfigured or disabled profile
yields ``(None, ())``. An enabled but invalid profile yields
``(None, issues)``: the Vulkan profile is not activated and Core is left
without it, while every non-inference feature stays available.
"""
    if profile is None or not profile.enabled:
        return None, ()
    issues = validate_profile(profile, hash_file=hash_file)
    if issues:
        return None, issues
    return build_observed_server(profile), ()
