# obs-control

Controla **OBS Studio en directo** desde la terminal: grabar, cambiar de escena, silenciar el micro, crear escenas y fuentes, cambiar la resolución del lienzo… Todo con comandos cortos en español y salida opcional en JSON, pensado también para que lo use un agente de IA (Claude Code, Codex, etc.).

Funciona sobre [obs-websocket](https://github.com/obsproject/obs-websocket), que viene incluido en OBS 28 o posterior.

## Instalación

```bash
pip install "git+https://github.com/AndresFelipe077/agent-tools.git#subdirectory=obs-control"
# o, desde una copia local:
pip install -e .
```

## Activar el servidor WebSocket en OBS

En OBS ve a **Herramientas → Ajustes del servidor WebSocket**, marca **Activar** y deja la autenticación activada.

`obs-control` lee el puerto y la contraseña de la configuración de OBS (`~/.config/obs-studio/plugin_config/obs-websocket/config.json`), así que en el mismo equipo no tienes que configurar nada más. Para conectarte a otro equipo usa `OBS_HOST`, `OBS_PORT` y `OBS_PASSWORD`.

## Uso

```bash
obs-control estado                       # escena, grabación, directo, cámara virtual
obs-control grabar iniciar|parar|pausar|reanudar
obs-control directo iniciar|parar
obs-control escenas                      # lista (★ = activa)
obs-control escena "pantalla"            # vale el nombre a medias
obs-control audios
obs-control silenciar Mic si|no|alternar
obs-control volumen Mic -10              # en dB
obs-control captura [--escena X] [ruta.png]
obs-control camara iniciar               # cámara virtual
obs-control replay guardar
```

### Construir escenas

```bash
obs-control nueva-escena "Pantalla + cámara"
obs-control crear color Fondo --escena "Pantalla + cámara" --color "#0a0c11" --ajustar estirar
obs-control crear pantalla Pantalla --escena "Pantalla + cámara"
obs-control crear camara Cámara --escena "Pantalla + cámara" --ajustar llenar --pos 1400,770 --tam 480,270
obs-control crear texto Titulo --texto "Hola" --tamano-letra 120 --pos 100,100
obs-control crear navegador Portada -s is_local_file=true -s local_file='"/ruta/portada.html"'
obs-control reusar Cámara --escena "Otra escena"   # reutiliza una fuente existente
obs-control colocar Cámara --ajustar llenar --pos 0,540 --tam 960,540
obs-control capa Cámara arriba
obs-control cambiar-texto Titulo "Nuevo texto"
obs-control quitar Cámara --escena "Otra escena"
```

Opciones de `--ajustar`: `llenar` (cubre la zona recortando lo que sobra), `encajar` (cabe entera), `estirar` o `ninguno`.

Tipos de `crear`: `pantalla`, `ventana`, `camara`, `mic`, `audio-escritorio`, `imagen`, `video`, `texto`, `color`, `navegador`.

### Perfiles, colecciones y lienzo

```bash
obs-control perfil "Horizontal" --crear
obs-control lienzo 1920x1080 --fps 30
obs-control coleccion "Mis escenas 16:9" --crear
obs-control colecciones
```

Con un perfil y una colección por formato (por ejemplo vertical 1080x1920 y horizontal 1920x1080) cambias de uno a otro sin romper las escenas del otro.

## Llevar tu OBS a otro equipo (exportar / importar)

Exporta **todo** (perfiles, colecciones de escenas y los archivos que usan: imágenes, vídeos, páginas HTML con su CSS, carpetas de diapositivas, LUTs, scripts…) y lo montas en otro equipo **Linux, Windows o macOS** sin empezar de cero. No necesita OBS abierto.

```bash
# En el equipo de origen
obs-control exportar mi-obs.zip            # o una carpeta: obs-control exportar mi-obs/
obs-control exportar --coleccion "Directo" --perfil "Horizontal" directo.zip   # solo una parte

# En el equipo nuevo (cierra OBS antes)
obs-control importar mi-obs.zip --activar
```

Qué hace al importar:

- Copia los archivos a `~/OBS-media/<paquete>` (cámbialo con `--media`) y apunta las fuentes ahí.
- **Convierte las fuentes propias de cada sistema** y mantiene nombres, posiciones, filtros y volúmenes:

  | | Linux | Windows | macOS |
  |---|---|---|---|
  | Cámara | V4L2 | DirectShow | AVFoundation |
  | Pantalla / ventana | PipeWire | Captura de monitor / ventana | ScreenCaptureKit |
  | Micrófono | PulseAudio | WASAPI | CoreAudio |
  | Audio del escritorio | PulseAudio | WASAPI | ScreenCaptureKit |

  Al abrir OBS solo tienes que elegir el dispositivo concreto (qué cámara, qué pantalla). `importar` te dice cuáles.
- Las carpetas de grabación se adaptan a la carpeta de Vídeos del equipo nuevo.
- Los codificadores por hardware que no existen allí (NVENC en Mac, VA-API en Windows…) pasan a x264.
- Si ya hay un perfil o una colección con el mismo nombre, importa como «Nombre (2)». Con `--sobrescribir` los reemplaza y guarda una copia.
- Se niega a importar con OBS abierto, porque OBS lo sobrescribiría al salir.

🔐 Por defecto **no** se exportan la clave de emisión ni los tokens: se conserva el servicio (Twitch, YouTube…), pero vacío. Si quieres llevártelos, usa `--incluir-claves` y no compartas ese paquete.

## JSON para scripts y agentes

Todos los comandos aceptan `--json` antes del subcomando:

```bash
obs-control --json estado
```

## Notas

- En Wayland, la captura de pantalla usa PipeWire: la primera vez OBS te pide elegir la pantalla o ventana.
- OBS no dibuja una fuente de navegador hasta que su escena se muestra, así que `captura --escena` puede salir vacía para esas escenas.

## Ejemplo: Felpil Studio (16:9)

[`ejemplos/felpil-studio/`](ejemplos/felpil-studio/) monta un perfil y una colección **1920x1080** completos sin tocar tus otras escenas:

- Pantallas animadas en HTML (fuentes de navegador): **Ya empezamos**, **Vuelvo enseguida** y **Terminamos**
- `intro.html`: intro animada de ~9 s (logo → marca → título), pensada para grabarla como vídeo
- Escenas: Cámara completa, Solo pantalla, Pantalla + cámara y Lado a lado

```bash
./ejemplos/felpil-studio/crear-escenas-16x9.sh
```

El script copia la configuración de tu cámara y de tu captura de pantalla de la colección activa. Puedes indicar otras fuentes con `CAM_ORIGEN="Mi cámara" PAN_ORIGEN="Mi pantalla"`. Para cambiar textos o colores, edita los `.html` y `estilo.css` de `pantallas/`.

## Licencia

MIT
