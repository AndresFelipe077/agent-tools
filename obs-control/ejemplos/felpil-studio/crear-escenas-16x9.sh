#!/usr/bin/env bash
# Crea el perfil y la colección "Felpil Studio 16:9" en OBS (lienzo 1920x1080)
# reutilizando la cámara y la captura de pantalla de la colección actual.
set -euo pipefail

NOMBRE="Felpil Studio 16:9"
DIR="$(cd "$(dirname "$0")" && pwd)/pantallas"
CAM_ORIGEN="${CAM_ORIGEN:-Dispositivo de captura de video (V4L2)}"
PAN_ORIGEN="${PAN_ORIGEN:-Captura de pantalla (PipeWire)}"
# Python del entorno donde está instalado obs-control (tiene obsws-python)
PY="${PY:-$(head -1 "$(readlink -f "$(command -v obs-control)")" | sed 's/^#!//')}"
O=obs-control

# 1) Copiar ajustes de la cámara y la pantalla de la colección actual
ajustes() {
  "$PY" - "$1" <<'EOF'
import json, sys, logging, obsws_python as o
logging.getLogger("obsws_python").setLevel(100)
import os
c = json.load(open(os.path.expanduser("~/.config/obs-studio/plugin_config/obs-websocket/config.json")))
cl = o.ReqClient(host=os.environ.get("OBS_HOST", "localhost"), port=int(os.environ.get("OBS_PORT", c.get("server_port", 4455))),
                password=os.environ.get("OBS_PASSWORD", c.get("server_password", "")))
try:
    print(json.dumps(cl.get_input_settings(sys.argv[1]).input_settings))
except Exception:
    print("{}")
EOF
}
CAM_AJ=$(ajustes "$CAM_ORIGEN")
PAN_AJ=$(ajustes "$PAN_ORIGEN")

# 2) Perfil con lienzo 16:9 y colección nueva (no tocan las verticales)
$O perfil "$NOMBRE" --crear
$O lienzo 1920x1080 --fps 30
$O coleccion "$NOMBRE" --crear
DEFECTO=$($O --json escenas | "$PY" -c 'import json,sys; print("\n".join(json.load(sys.stdin)["escenas"]))')

sj() { "$PY" -c 'import json,sys; d=json.loads(sys.argv[1]); print(" ".join(f"-s {k}={json.dumps(v)}" for k,v in d.items()))' "$1"; }
pantalla_html() {  # escena, nombre-fuente, archivo
  $O crear navegador "$2" --escena "$1" --ajustar estirar \
     -s is_local_file=true -s local_file="\"$DIR/$3\"" -s restart_when_active=true \
     -s shutdown=false -s fps=30
}

# 3) Escenas
$O nueva-escena "Ya empezamos"
pantalla_html "Ya empezamos" "Felpil · Empezamos" empezamos.html

$O nueva-escena "Cámara completa"
eval "$O crear camara Cámara --escena 'Cámara completa' --ajustar llenar $(sj "$CAM_AJ")"

$O nueva-escena "Solo pantalla"
$O crear color "Fondo Felpil" --escena "Solo pantalla" --color "#0a0c11" --ajustar estirar
eval "$O crear pantalla Pantalla --escena 'Solo pantalla' --ajustar encajar $(sj "$PAN_AJ")"

$O nueva-escena "Pantalla + cámara"
$O reusar "Fondo Felpil" --escena "Pantalla + cámara" --ajustar estirar
$O reusar Pantalla --escena "Pantalla + cámara" --ajustar encajar
$O reusar Cámara --escena "Pantalla + cámara" --ajustar llenar --pos 1400,770 --tam 480,270

$O nueva-escena "Lado a lado"
$O reusar "Fondo Felpil" --escena "Lado a lado" --ajustar estirar
$O reusar Pantalla --escena "Lado a lado" --ajustar encajar --pos 40,150 --tam 1240,780
$O reusar Cámara --escena "Lado a lado" --ajustar llenar --pos 1320,150 --tam 560,780

$O nueva-escena "Vuelvo enseguida"
pantalla_html "Vuelvo enseguida" "Felpil · Pausa" pausa.html

$O nueva-escena "Terminamos"
pantalla_html "Terminamos" "Felpil · Fin" fin.html

# 4) Quitar la escena vacía que OBS crea por defecto y empezar por la portada
while IFS= read -r e; do [ -n "$e" ] && $O borrar-escena "$e" --si || true; done <<< "$DEFECTO"
$O escena "Ya empezamos"
$O escenas
