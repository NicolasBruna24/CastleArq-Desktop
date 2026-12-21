# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""System pages and their projections of observations already made by Core."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QGridLayout, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget,
)

from castlearq_desktop.core import xe_memory
from castlearq_desktop.ui.shell import card, line_icon
from castlearq_desktop.ui.styles import action_button, set_tone, text_label

UNKNOWN = "Sin verificar"
CONNECTION = {
    "disconnected": ("Sin conexión", "neutral"),
    "preparing": ("Preparando Core…", "info"),
    "connected": ("En ejecución", "success"),
    "stopping": ("Deteniendo Core…", "warning"),
    "error": ("Error de Core", "error"),
}


def observation(field, default=UNKNOWN):
    if isinstance(field, dict) and field.get("status") == "known":
        value = field.get("value")
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            return value
    return default


def memory_size(field):
    value = observation(field)
    if isinstance(value, int) and value >= 0:
        return f"{value / 2**30:,.2f}".replace(",", " ").replace(".", ",") + " GiB"
    return UNKNOWN


def gpu_memory(gpu, gpus):
    """Attach Xe counters only to the unique PCI function in this report."""
    bdf = observation(gpu.get("pci_address"), None)
    if bdf and sum(observation(g.get("pci_address"), None) == bdf for g in gpus) == 1:
        return xe_memory.snapshot(bdf)
    return None


def _size(count):
    return memory_size({"status": "known", "value": count})


def records(payload, field):
    values = payload.get(field)
    return [item for item in values if isinstance(item, dict)] if isinstance(values, list) else []


def runtime_state(item):
    status = item.get("availability", item.get("label"))
    if status in ("incompatible", "found_unusable"):
        return "Incompatible", "error"
    if item.get("available") is True or status == "available":
        return "Disponible", "success"
    if item.get("installed") is True:
        return "Instalado · no disponible" if item.get("available") is False else "Instalado", "warning"
    if item.get("available") is False or status in ("unavailable", "missing", "not installed", "not_found"):
        return "No disponible", "warning"
    return UNKNOWN, "neutral"


def selectable(label):
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def scroll_layout(scroll):
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    body = QWidget()
    layout = QVBoxLayout(body)
    layout.setContentsMargins(24, 15, 24, 22)
    layout.setSpacing(12)
    scroll.setWidget(body)
    return layout


def section(title, icon=None):
    panel = card()
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(16, 13, 16, 13)
    layout.setSpacing(8)
    header = QHBoxLayout()
    if icon:
        symbol = text_label()
        symbol.setPixmap(line_icon(icon).pixmap(18, 18))
        header.addWidget(symbol)
    header.addWidget(text_label(title, "section"), 1)
    layout.addLayout(header)
    return panel, layout


def form(layout):
    fields = QFormLayout()
    fields.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    fields.setHorizontalSpacing(18)
    fields.setVerticalSpacing(6)
    layout.addLayout(fields)
    return fields


def field(fields, name, value=UNKNOWN):
    label = selectable(text_label(str(value), wrap=True))
    fields.addRow(text_label(name, "muted", wrap=True), label)
    return label


def store_text(store):
    if store is None or not store.path:
        return UNKNOWN, "Core todavía no ha confirmado la ruta efectiva."
    location = {"config": "Configuración de Core", "default": "Ruta predeterminada",
                "env": "Variable de entorno", "legacy": "Ruta histórica"}.get(store.source, store.source)
    existence = {True: "Directorio presente", False: "Directorio aún no creado"}.get(store.exists)
    return store.path, " · ".join(filter(None, (location, existence)))


class HardwarePage(QScrollArea):
    def __init__(self, on_refresh, parent=None, gguf_panel=None):
        super().__init__(parent)
        layout = scroll_layout(self)

        row = QHBoxLayout()
        self.notice = text_label(wrap=True, role="muted")
        row.addWidget(self.notice, 1)
        self.refresh = action_button("Actualizar diagnóstico")
        self.refresh.clicked.connect(on_refresh)
        row.addWidget(self.refresh)
        layout.addLayout(row)

        overview = QGridLayout()
        overview.setSpacing(12)
        summary = (
            ("CPU", "cpu", "cpu"),
            ("GPU", "gpu", "primary_gpu"),
            ("RAM", "memory", "ram"),
            ("VRAM", "memory", "vram"),
        )
        for column, (title, icon, attribute) in enumerate(summary):
            panel, box = section(title, icon)
            value = text_label(UNKNOWN, "value", wrap=True)
            setattr(self, attribute, value)
            box.addWidget(value)
            if title == "VRAM":
                box.addWidget(text_label("Capacidad informada de la primera GPU", "caption", wrap=True))
            box.addStretch()
            overview.addWidget(panel, 0, column)
            overview.setColumnStretch(column, 1)
        layout.addLayout(overview)

        system, system_layout = section("Sistema y memoria", "cpu")
        fields = form(system_layout)
        self.os = field(fields, "Sistema operativo")
        self.arch = field(fields, "Arquitectura")
        self.threads = field(fields, "Procesadores lógicos")
        self.cores = field(fields, "Núcleos físicos", "Core no los informa")
        self.ram_available = field(fields, "RAM disponible", "Core no la informa")
        layout.addWidget(system)

        graphics, graphics_layout = section("Dispositivos gráficos", "gpu")
        self.gpu_notice = text_label(role="muted", wrap=True)
        graphics_layout.addWidget(self.gpu_notice)
        self.gpus = QVBoxLayout()
        graphics_layout.addLayout(self.gpus)
        self.vulkan = text_label(role="caption", wrap=True)
        graphics_layout.addWidget(self.vulkan)
        layout.addWidget(graphics)

        runtimes, runtime_layout = section("Runtimes y backends", "bolt")
        self.runtime_rows = QVBoxLayout()
        runtime_layout.addLayout(self.runtime_rows)
        self.runtime_notice = text_label(role="muted", wrap=True)
        runtime_layout.addWidget(self.runtime_notice)
        self.backends = field(form(runtime_layout), "Backends de detección")
        layout.addWidget(runtimes)

        if gguf_panel is not None:
            layout.addWidget(gguf_panel)

        core, core_layout = section("Core y almacenamiento", "shield")
        self.connection = text_label(role="badge")
        core_layout.addWidget(self.connection, 0, Qt.AlignmentFlag.AlignLeft)
        self.store_path = selectable(text_label(UNKNOWN, wrap=True))
        self.store_path.setAccessibleName("ModelStore activo")
        self.store_notice = text_label(role="caption", wrap=True)
        core_layout.addWidget(text_label("ModelStore activo", "muted"))
        core_layout.addWidget(self.store_path)
        core_layout.addWidget(self.store_notice)
        self.diagnostics = action_button("Detalles del proceso")
        self.diagnostics.setCheckable(True)
        self.details = QWidget()
        self.diagnostic_fields = form(QVBoxLayout(self.details))
        self.details.hide()
        self.diagnostics.toggled.connect(self.details.setVisible)
        core_layout.addWidget(self.diagnostics, 0, Qt.AlignmentFlag.AlignLeft)
        core_layout.addWidget(self.details)
        layout.addWidget(core)
        layout.addStretch()

        self.set_connection("disconnected")
        self.set_store(None)
        self.set_detection()
        self.set_runtimes()

    def set_connection(self, state, *, refresh_allowed=False):
        caption, tone = CONNECTION[state]
        self.connection.setText(caption)
        set_tone(self.connection, tone)
        self.refresh.setEnabled(refresh_allowed and state == "connected")

    def set_store(self, store):
        path, detail = store_text(store)
        self.store_path.setText(path)
        self.store_notice.setText(detail)

    def set_detection(self, payload=None, *, loading=False, failed=False):
        self.notice.setText(
            "Consultando detección de Core…" if loading else
            "Falló la detección de Core. Puedes volver a actualizar." if failed else
            "Detección reportada por Core. La capacidad de inferencia se verifica por separado."
            if payload is not None else "Conecta Core para obtener el diagnóstico de este equipo."
        )
        set_tone(self.notice, "error" if failed else "neutral")
        report = payload or {}
        cpu = report.get("cpu") or {}
        system = report.get("system") or {}
        memory = report.get("memory") or {}
        self.cpu.setText(str(observation(cpu.get("model"))))
        self.os.setText(str(observation(system.get("operating_system"))))
        self.arch.setText(str(observation(cpu.get("architecture"), observation(system.get("architecture")))))
        self.threads.setText(str(observation(cpu.get("cores"))))
        self.ram.setText(memory_size(memory.get("total_bytes")))
        clear(self.gpus)
        gpus = records(report, "gpus")
        first_gpu = gpus[0] if gpus else {}
        empty = "No detectada" if payload is not None and not gpus else UNKNOWN
        self.primary_gpu.setText(str(observation(first_gpu.get("name"), empty)))
        samples = [gpu_memory(gpu, gpus) for gpu in gpus]
        self.vram.setText(_size(samples[0][0]) if samples and samples[0]
                          else memory_size(first_gpu.get("vram_bytes")))
        self.gpu_notice.setText(
            f"{len(gpus)} GPU detectadas" if len(gpus) > 1 else "1 GPU detectada" if gpus else
            "Core no detectó dispositivos gráficos." if payload is not None else
            "Dispositivos gráficos sin verificar."
        )
        for gpu, sample in zip(gpus, samples):
            panel = QWidget()
            layout = QVBoxLayout(panel)
            layout.setContentsMargins(0, 3, 0, 3)
            layout.addWidget(text_label(str(observation(gpu.get("name"), "GPU sin nombre informado")), "value", wrap=True))
            fields = form(layout)
            field(fields, "Controlador", observation(gpu.get("driver")))
            field(fields, "Dirección PCI", observation(gpu.get("pci_address")))
            if sample:
                total, used = sample
                field(fields, "VRAM dedicada utilizable (Xe)", _size(total))
                field(fields, "En uso (estimación Xe)", _size(used))
                field(fields, "Libre (estimación por diferencia)", _size(total - used))
            else:
                field(fields, "VRAM total detectada", memory_size(gpu.get("vram_bytes")))
                field(fields, "VRAM disponible", memory_size(gpu.get("vram_available_bytes")))
                field(fields, "VRAM utilizada", "No disponible")
            field(fields, "Capacidad física instalada", "No verificada")
            field(fields, "Memoria compartida con el sistema", "No disponible")
            self.gpus.addWidget(panel)
        backends = records(report, "backends")
        rows = [f"{item['name']} · {runtime_state(item)[0].lower()}" for item in backends
                if isinstance(item.get("name"), str)]
        self.backends.setText("\n".join(rows) or UNKNOWN)


    def set_runtimes(self, detection=None, runtime=None, openvino=None, *, loading=False, failed=False):
        clear(self.runtime_rows)
        discovered = records(detection or {}, "runtimes")
        for item in discovered:
            name = item.get("name")
            if not isinstance(name, str) or (runtime is not None and "llama.cpp" in name):
                continue
            backends = item.get("supported_backends")
            details = "Backends reportados por la detección: " + ", ".join(
                backend for backend in backends if isinstance(backend, str)
            ) if isinstance(backends, list) and backends else ""
            add_state_row(self.runtime_rows, name, *runtime_state(item), details)
        devices = records(runtime or {}, "devices")
        lines = []
        for device in devices:
            if device.get("backend") != "Vulkan" or not device.get("identifier"):
                continue
            fact = " · ".join(filter(None, (device["identifier"], device.get("name"))))
            identity = device.get("physical_identity") or {}
            if isinstance(identity, dict) and identity.get("pci_bdf") and identity.get("status") == "verified":
                fact += f" · PCI {identity['pci_bdf']}"
            else:
                fact += " · PCI sin confirmar por el runtime"
            total, free = device.get("memory_total_mib"), device.get("memory_available_mib")
            if type(total) is int:
                fact += f" · {total} MiB totales informados por el runtime"
            if type(free) is int:
                fact += f" · {free} MiB disponibles"
            lines.append(fact)
        status = (runtime or {}).get("device_enumeration_status")
        if lines:
            self.vulkan.setText("Vulkan reconocido por llama.cpp\n" + "\n".join(lines))
        elif status == "no_devices":
            self.vulkan.setText("El ejecutable resuelto no enumeró dispositivos Vulkan.")
        else:
            self.vulkan.setText("Dispositivos Vulkan del ejecutable resuelto sin verificar.")

        if runtime is not None:
            resolved = runtime["runtime"]
            capability = runtime.get("capability") or {}
            version = observation(resolved.get("version"))
            path = observation(resolved.get("executable_path"))
            backends = capability.get("supported_backends")
            description = f"{version}\n{path}"
            if isinstance(backends, list) and backends:
                description += "\nBackends del ejecutable: " + ", ".join(
                    backend for backend in backends if isinstance(backend, str)
                )
            add_state_row(self.runtime_rows, "llama.cpp · ejecutable seleccionado",
                          *runtime_state(resolved), description)
        if openvino is not None:
            add_state_row(self.runtime_rows, "OpenVINO", *runtime_state(openvino), openvino_detail(openvino))
        self.runtime_notice.setText(
            "Consultando runtimes…" if loading else
            "Parte del diagnóstico de runtimes no se pudo consultar." if failed else
            "Core todavía no ha informado runtimes." if not (discovered or runtime or openvino) else ""
        )


def clear(layout):
    while layout.count():
        child = layout.takeAt(0).widget()
        child.hide()
        child.deleteLater()


def add_state_row(layout, name, status, tone, detail=""):
    row = QWidget()
    line = QHBoxLayout(row)
    line.setContentsMargins(0, 3, 0, 3)
    identity = QVBoxLayout()
    identity.setSpacing(3)
    identity.addWidget(text_label(name, "value", wrap=True))
    if detail:
        identity.addWidget(selectable(text_label(detail, "caption", wrap=True)))
    line.addLayout(identity, 1)
    badge = text_label(status, "badge")
    set_tone(badge, tone)
    line.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
    layout.addWidget(row)


def openvino_detail(report):
    if report.get("installed") is False:
        return "La dependencia openvino está ausente del intérprete privado."
    if report.get("available") is False:
        return "Core no pudo inicializar OpenVINO en el intérprete privado."
    if report.get("genai_available") is False:
        return "OpenVINO GenAI no está disponible en el intérprete privado."
    return str(report.get("version") or "Versión sin verificar")


class GgufProfilePanel(QWidget):
    """Public configuration surface for the general observed-Vulkan GGUF chat.

It reuses the existing section/field/button vocabulary of the system pages
and delegates every decision to the injected callbacks owned by MainWindow:
detection, verified save, and activation toggling. The panel never computes
hashes, PCI identities, or fingerprints itself; it only presents facts
produced by Core probes and the validated persisted profile.
    """

    detect_requested = Signal()
    save_requested = Signal()
    activation_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel, layout = section("Chat GGUF general (Vulkan)", "bolt")
        outer.addWidget(panel)

        header = QHBoxLayout()
        self.status = text_label("Sin configurar", "badge")
        header.addWidget(self.status)
        header.addStretch()
        layout.addLayout(header)
        self.notice = text_label(
            "Detecta el runtime instalado y elige un dispositivo Vulkan para "
            "habilitar el chat GGUF persistente. La admisión de modelos la "
            "decide Core; este panel no la sustituye.",
            "caption", wrap=True,
        )
        layout.addWidget(self.notice)

        self.detect = action_button("Detectar runtime y dispositivos")
        self.detect.setAccessibleName("Detectar runtime y dispositivos Vulkan")
        self.detect.clicked.connect(self.detect_requested.emit)
        layout.addWidget(self.detect, 0, Qt.AlignmentFlag.AlignLeft)

        rows = form(layout)
        self.device = QComboBox()
        self.device.setAccessibleName("Dispositivo Vulkan")
        self.device.currentIndexChanged.connect(self._refresh_pci)
        rows.addRow(text_label("Dispositivo Vulkan", "muted"), self.device)
        self.pci = text_label("Sin determinar", "caption", wrap=True)
        self.pci.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rows.addRow(text_label("Identidad PCI", "muted"), selectable(self.pci))
        self.icd = QComboBox()
        self.icd.setAccessibleName("Manifiesto ICD Vulkan")
        rows.addRow(text_label("Manifiesto ICD", "muted"), self.icd)

        buttons = QHBoxLayout()
        self.save = action_button("Verificar y guardar configuración")
        self.save.setAccessibleName("Verificar y guardar configuración del chat GGUF")
        self.save.clicked.connect(self.save_requested.emit)
        buttons.addWidget(self.save)
        self.activation = action_button("Activar chat GGUF general")
        self.activation.setAccessibleName("Activar o desactivar el chat GGUF general")
        self.activation.setCheckable(True)
        self.activation.toggled.connect(self.activation_changed.emit)
        buttons.addWidget(self.activation)
        layout.addLayout(buttons)

        self.issues = text_label(wrap=True, role="caption")
        layout.addWidget(self.issues)

        self._devices = ()
        self.save.setEnabled(False)
        self.activation.setEnabled(False)

    # -- presentation -------------------------------------------------------
    def set_status(self, caption, tone="neutral"):
        self.status.setText(caption)
        set_tone(self.status, tone)

    def show_issues(self, issues):
        self.issues.setText("\n".join(issues) if issues else "")

    def set_discovery(self, devices, icd_candidates):
        """Populate device and ICD choices from freshly probed facts."""
        self._devices = tuple(devices)
        previous_device = self.device.currentData()
        previous_icd = self.icd.currentData()
        self.device.clear()
        self.device.addItem("Sin dispositivo seleccionado", None)
        for device in self._devices:
            self.device.addItem(device.label, device.identifier)
        if previous_device is not None:
            index = self.device.findData(previous_device)
            if index >= 0:
                self.device.setCurrentIndex(index)
        elif len(self._devices) == 1:
            # A single enumerable device is unambiguous: select it so the
            # verified PCI facts become visible. Several devices always
            # require an explicit selection.
            self.device.setCurrentIndex(1)
        self.icd.clear()
        self.icd.addItem("Sin manifiesto seleccionado", None)
        for path in icd_candidates:
            self.icd.addItem(path, path)
        if previous_icd is not None:
            index = self.icd.findData(previous_icd)
            if index >= 0:
                self.icd.setCurrentIndex(index)
        elif len(icd_candidates) == 1:
            self.icd.setCurrentIndex(1)
        prepared = bool(self._devices) and bool(icd_candidates)
        self.save.setEnabled(prepared)
        self._refresh_pci()

    def set_activation(self, enabled, *, interactive):
        """Reflect the persisted activation state without emitting signals."""
        self.activation.blockSignals(True)
        self.activation.setChecked(bool(enabled))
        self.activation.setText("Desactivar chat GGUF general" if enabled else "Activar chat GGUF general")
        self.activation.setEnabled(interactive)
        self.activation.blockSignals(False)

    def current_device(self):
        return self.device.currentData()

    def current_icd(self):
        return self.icd.currentData()

    def _refresh_pci(self):
        identifier = self.current_device()
        device = next((item for item in self._devices if item.identifier == identifier), None)
        if device is None or device.pci_bdf is None:
            self.pci.setText("Sin determinar")
        elif device.pci_source == "runtime":
            self.pci.setText(f"{device.pci_bdf} · reportada por el runtime")
        else:
            self.pci.setText(f"{device.pci_bdf} · asociada por detección del sistema")


class SettingsPage(QScrollArea):
    def __init__(self, *, private_version, private_identity, autostart, parent=None):
        from importlib.metadata import PackageNotFoundError, version

        from castlearq_desktop.core.version_admission import SUPPORTED_CORE_VERSIONS

        super().__init__(parent)
        layout = scroll_layout(self)
        general, box = section("General", "settings")
        rows = form(box)
        self.connection = text_label(role="badge")
        status = QHBoxLayout()
        status.addWidget(self.connection)
        status.addStretch()
        rows.addRow(text_label("Estado de Core", "muted"), status)
        field(rows, "Inicio de Core", "Automático · candidato privado verificado" if autostart else "Manual")
        layout.addWidget(general)

        storage, box = section("Almacenamiento", "library")
        self.store_path = selectable(text_label(UNKNOWN, wrap=True))
        self.store_path.setAccessibleName("Ruta efectiva del ModelStore")
        box.addWidget(text_label("Ruta efectiva del ModelStore", "muted"))
        box.addWidget(self.store_path)
        self.store_notice = text_label(role="caption", wrap=True)
        box.addWidget(self.store_notice)
        layout.addWidget(storage)

        runtimes, box = section("Runtimes", "bolt")
        self.runtime = field(form(box), "Ejecutable resuelto por Core")
        self.runtime_button = action_button("Ver diagnóstico de runtimes", "link")
        box.addWidget(self.runtime_button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(runtimes)

        updates, self.updates_layout = section("Actualizaciones", "download")
        layout.addWidget(updates)

        advanced_panel, advanced_layout = section("Intérprete y proceso de Core", "cpu")
        self.advanced_button = action_button("Avanzado")
        self.advanced_button.setAccessibleName("Mostrar intérprete y controles de Core")
        self.advanced_button.setCheckable(True)
        advanced_layout.addWidget(self.advanced_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.advanced = QWidget()
        self.advanced_layout = QVBoxLayout(self.advanced)
        self.advanced_layout.setContentsMargins(0, 0, 0, 0)
        self.advanced.hide()
        self.advanced_button.toggled.connect(self.advanced.setVisible)
        advanced_layout.addWidget(self.advanced)
        layout.addWidget(advanced_panel)

        about, box = section("Acerca de CastleArq", "shield")
        rows = form(box)
        try:
            desktop_version = version("castlearq-desktop")
        except PackageNotFoundError:
            desktop_version = UNKNOWN
        field(rows, "Versión de Desktop", desktop_version)
        field(rows, "Licencia de Desktop", "Apache-2.0")
        self.core_version = field(rows, "Versión declarada de Core", private_version or UNKNOWN)
        field(rows, "Compatibilidad pública", ", ".join(sorted(SUPPORTED_CORE_VERSIONS)))
        if private_version:
            status = "Instalación verificada mediante su manifiesto exacto" if private_identity else UNKNOWN
            field(rows, "Autorización privada", status)
            if private_identity:
                field(rows, "Árbol de Core", private_identity["tree"])
                field(rows, "SHA-256 del paquete Core", private_identity["wheel_sha256"])
        layout.addWidget(about)
        layout.addStretch()
        self.private_version = private_version
        self.set_store(None)
        self.set_connection("disconnected")

    def set_connection(self, state, version=None):
        caption, tone = CONNECTION[state]
        self.connection.setText(caption)
        set_tone(self.connection, tone)
        self.core_version.setText(self.private_version or version or UNKNOWN)

    def set_store(self, store):
        path, detail = store_text(store)
        self.store_path.setText(path)
        self.store_notice.setText(detail)

    def set_runtime(self, payload):
        runtime = payload.get("runtime") if payload else None
        if runtime is None:
            self.runtime.setText(UNKNOWN)
            return
        status, _ = runtime_state(runtime)
        path = observation(runtime.get("executable_path"))
        self.runtime.setText(f"{status}\n{path}")
