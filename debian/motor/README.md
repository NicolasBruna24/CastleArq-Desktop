# Motor B · insumo interno de DEB-07

Se conserva la receta de b10666 para Ubuntu 26.10 amd64. Las referencias y condiciones de terceros se encuentran en ORIGIN, nativos.tsv y llama-b10666.NOTICES. Las dos licencias externas provienen de las revisiones de LICENSE enlazadas en ORIGIN. web.tsv es un inventario de exclusión de exp1-1. motor.tsv es la lista de nombres de referencia del binario oficial antes de excluir la UI. Los hashes de entrada efectivos de exp1-2 están en ../b10666.tsv y ../build.py.

Para reproducir el tar se requieren las versiones de toolchain.txt y un árbol fuera de Git. Verificar el índice firmado de Ubuntu y obtener libssl-dev 3.5.5-1ubuntu3 según ssl.info (cabeceras únicamente). Python 3.14, GCC 15, CMake, Make, glslc y Vulkan SDK de Ubuntu. Usar el tar de fuentes de https://github.com/ggml-org/llama.cpp/archive/refs/tags/b10666.tar.gz. build.bash valida las sumas, identidad PAX y release antes de compilar, sin modificar upstream. Ejecutar desde esta carpeta con SRC, HDR y OUT absolutos, OUT nuevo.

~~~bash
set -eu
mkdir "$OUT"
env -i PATH=/usr/bin:/bin bash build.bash "$SRC" "$HDR" "$OUT/work"
bash pack.bash "$OUT/work" "$PWD" "$OUT"
echo "97fb9fe4d1a6d98dd7d297e148c6d99100d8c8f5b86147eb992d9f8fa039751c  $OUT/motor-b10666-no-ui-amd64.tar.gz" | sha256sum -c -
~~~

Mantener desactivadas la compilación de la UI y su descarga. Los directorios dist deben estar ausentes. El tar interno aprobado contiene una nota de evaluación de su procedencia que no se instala. Se instala el fichero ORIGIN de esta receta. No usar binarios auxiliares ni plugins RPC generados por la compilación.

Para el DEB se puede utilizar directamente el tar autorizado. Desde la raíz de Desktop con CORE en 4550b84f56d927dc4fa5102dbc8950d5994ffd06 e INPUTS con dicho tar y las ruedas packaging 26.3 y setuptools 84.2.1, ejecutar:

~~~bash
python3.14 -IBS debian/build.py --inputs "$INPUTS" --core "$CORE" --output "$OUT"
~~~

Las ruedas se validan por hash. El instalador no necesita realizar este paso. Probar con test_package.py sobre el archivo y con test_release.py sobre dos extracciones dpkg-deb -R (anterior, nueva) y el tar del motor. Ejecutar test_private.py, test_window.py y test_upgrade.py con Python 3.14 -IBS y la ruta absoluta de la extracción nueva, en sesión Intel de prueba con puertos 8000 y 8080 libres.
