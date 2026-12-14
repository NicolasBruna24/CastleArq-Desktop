# Reproducción y recuperación — CastleArq Desktop 0.1.1 (Qt desde PyPI)

`castlearq-desktop-0.1.1-linux-x86_64.tar.gz` es el candidato integrado de distribución que elimina la redistribución binaria de Qt, PySide6 y Shiboken6 por parte de CastleArq e incorpora la corrección de **Biblioteca**, el **Chat GGUF público (Vulkan)** acreditado y el **ModelStore** unificado bajo XDG.

## 1. Verificar e instalar el candidato

1. Comprueba el manifiesto externo del archivo comprimido:
   ```bash
   sha256sum --check --strict castlearq-desktop-0.1.1-linux-x86_64.tar.gz.sha256
   ```
2. Extrae el paquete en un directorio limpio y verifica su manifiesto interno:
   ```bash
   tar -xzf castlearq-desktop-0.1.1-linux-x86_64.tar.gz
   cd castlearq-desktop-0.1.1-linux-x86_64
   sha256sum --check --strict SHA256SUMS
   ```
3. Ejecuta `./install.sh` con una cuenta de usuario normal (sin `sudo`). En la primera instalación, el instalador consulta `pypi.org` y descarga desde `files.pythonhosted.org` los dos wheels oficiales exactos (`shiboken6 6.12.0` y `PySide6-Essentials 6.12.0`), verificando tamaño, etiquetas ABI y SHA-256 antes de instalarlos en `app/desktop-env`.
4. Si una instalación anterior quedó interrumpida (por ejemplo, por corte de red), repite `./install.sh` con las mismas opciones para recuperarla o ejecuta `./install.sh --uninstall` para limpiar el registro transaccional conservando todos los datos del usuario (`ModelStore`, conversaciones SQLite, `config.toml`, perfil GGUF y preferencias).

## 2. Reconstruir de forma determinista el archivo `.tar.gz`

Desde la raíz de este directorio de entrega:

```bash
bash validation/reempacar.sh "$PWD" /tmp/castlearq-desktop-0.1.1-reempaquetado.tar.gz
sha256sum /tmp/castlearq-desktop-0.1.1-reempaquetado.tar.gz
```

El hash SHA-256 obtenido debe coincidir byte a byte con `castlearq-desktop-0.1.1-linux-x86_64.tar.gz.sha256`.

## 3. Recuperación de la instalación permanente del equipo

Esta campaña no modifica `$HOME/.local/share/castlearq-desktop` ni `$HOME/.local/bin/castlearq-desktop`. Las huellas previas y posteriores a la validación se conservan en `evidence/permanente-antes/` y `evidence/permanente-despues/`. En caso de necesitar auditar o revertir la instalación permanente histórica, sigue vigente el procedimiento acreditado en `../CastleArq-Desktop-Almacenamiento-Actualizacion-Permanente/INFORME.md` y `../CastleArq-Desktop-Almacenamiento-Consolidado/MIGRACION-Y-REVERSION.md`.

## 4. Repetir las auditorías y validaciones focalizadas

- **Auditoría recursiva de ausencia de binarios Qt**:
  ```bash
  python3.14 -I -B validation/auditar_ausencia_qt.py castlearq-desktop-0.1.1-linux-x86_64.tar.gz
  ```
- **Pruebas focalizadas de seguridad, errores de red, interrupción y desinstalación del instalador** (sobre perfiles temporales aislados bajo `/tmp`, sin tocar `$HOME`):
  ```bash
  python3.14 -I -B validation/probar_instalador.py "$PWD/castlearq-desktop-0.1.1-linux-x86_64"
  ```
- **Validación gráfica X11 en perfil aislado** (requiere `DISPLAY` X11 activo y `QT_QPA_PLATFORM=xcb`):
  ```bash
  python3.14 -I -B validation/validar_x11_limpio.py "$PWD/castlearq-desktop-0.1.1-linux-x86_64.tar.gz"
  ```

El manifiesto externo `SHA256SUMS` en la raíz de este directorio protege el candidato, la documentación de licencias, los guiones de validación y todas las evidencias generadas.
