"""Exportar / importar toda la configuración de OBS entre equipos (Linux, Windows, macOS).

Un paquete exportado es una carpeta (o un .zip) con:

    manifest.json        qué hay dentro, desde qué sistema y versión de OBS
    LEEME.txt            instrucciones para humanos
    scenes/*.json        colecciones de escenas (rutas reescritas a {{OBS_MEDIA}})
    profiles/<dir>/...   perfiles (basic.ini, encoders; service.json sin claves)
    media/...            imágenes, vídeos, HTML (con su carpeta), LUTs, scripts...

Al importar, las rutas {{OBS_MEDIA}} apuntan a la carpeta donde se copian los
archivos en el equipo nuevo, y las fuentes propias de cada sistema (cámara,
captura de pantalla, audio, texto GDI+) se convierten a las equivalentes.
"""
from __future__ import annotations

import configparser
import datetime as _dt
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

FORMATO = 1
TOKEN = "{{OBS_MEDIA}}"
LIMITE_CARPETA_HTML = 200 * 1024 * 1024  # no copiar carpetas enormes por un .html

# ───────────────────────────── sistema y rutas ─────────────────────────────


def sistema_actual() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def dirs_config_candidatos() -> list[Path]:
    home = Path.home()
    so = sistema_actual()
    if so == "windows":
        return [Path(os.environ.get("APPDATA", home / "AppData/Roaming")) / "obs-studio"]
    if so == "macos":
        return [home / "Library/Application Support/obs-studio"]
    xdg = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    return [xdg / "obs-studio", home / ".var/app/com.obsproject.Studio/config/obs-studio"]


def dir_config(explicito: str | None = None) -> Path:
    """Carpeta de configuración de OBS (OBS_CONFIG_DIR o --config tienen prioridad)."""
    if explicito:
        return Path(explicito).expanduser()
    if os.environ.get("OBS_CONFIG_DIR"):
        return Path(os.environ["OBS_CONFIG_DIR"]).expanduser()
    cands = dirs_config_candidatos()
    for c in cands:
        if (c / "basic").is_dir():
            return c
    return cands[0]


def dir_videos() -> Path:
    home = Path.home()
    if sistema_actual() == "linux":
        try:
            r = subprocess.run(["xdg-user-dir", "VIDEOS"], capture_output=True, text=True, timeout=3)
            p = Path(r.stdout.strip())
            if r.returncode == 0 and p.is_dir() and p != home:
                return p
        except (OSError, subprocess.SubprocessError):
            pass
    for n in ("Videos", "Movies", "Vídeos"):
        if (home / n).is_dir():
            return home / n
    return home


def obs_abierto() -> bool:
    try:
        if sistema_actual() == "windows":
            r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq obs64.exe"], capture_output=True, text=True)
            return "obs64.exe" in r.stdout
        nombre = "OBS" if sistema_actual() == "macos" else "obs"
        return subprocess.run(["pgrep", "-x", nombre], capture_output=True).returncode == 0
    except OSError:
        return False


# ───────────────────────────── INI de OBS ─────────────────────────────


def leer_ini(p: Path) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str  # conservar mayúsculas de las claves
    cp.read(p, encoding="utf-8-sig")
    return cp


def escribir_ini(cp: configparser.ConfigParser, p: Path) -> None:
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        cp.write(f, space_around_delimiters=False)


# ───────────────────────────── conversión entre sistemas ─────────────────────────────
# familia → tipo de fuente en cada sistema (OBS 30+)
FAMILIAS = {
    "camara": {"linux": "v4l2_input", "windows": "dshow_input", "macos": "macos-avcapture"},
    "pantalla": {"linux": "pipewire-screen-capture-source", "windows": "monitor_capture",
                 "macos": "screen_capture"},
    "ventana": {"linux": "pipewire-screen-capture-source", "windows": "window_capture",
                "macos": "screen_capture"},
    "mic": {"linux": "pulse_input_capture", "windows": "wasapi_input_capture",
            "macos": "coreaudio_input_capture"},
    "escritorio": {"linux": "pulse_output_capture", "windows": "wasapi_output_capture",
                   "macos": "sck_audio_capture"},
}
TIPO_A_FAMILIA = {
    "v4l2_input": "camara", "dshow_input": "camara", "macos-avcapture": "camara",
    "av_capture_input": "camara", "av_capture_input_v2": "camara", "pipewire-camera-source": "camara",
    "pipewire-screen-capture-source": "pantalla", "pipewire-desktop-capture-source": "pantalla",
    "xshm_input": "pantalla", "monitor_capture": "pantalla", "display_capture": "pantalla",
    "game_capture": "pantalla",
    "pipewire-window-capture-source": "ventana", "xcomposite_input": "ventana",
    "window_capture": "ventana",
    "pulse_input_capture": "mic", "alsa_input_capture": "mic", "jack_input_client": "mic",
    "wasapi_input_capture": "mic", "coreaudio_input_capture": "mic",
    "pulse_output_capture": "escritorio", "wasapi_output_capture": "escritorio",
    "wasapi_process_output_capture": "escritorio", "coreaudio_output_capture": "escritorio",
    "sck_audio_capture": "escritorio",
}
# screen_capture de macOS distingue pantalla/ventana con "type"
MAC_SCK_TIPO = {"pantalla": 0, "ventana": 1}


def _texto_gdi_a_ft2(s: dict) -> dict:
    font = s.get("font", {"face": "Sans Serif", "size": 72, "flags": 0, "style": "Regular"})
    color = s.get("color", 0xFFFFFFFF)
    # GDI+ usa BGR sin alfa en "color" y opacidad aparte
    return {"text": s.get("text", ""), "font": font, "color1": color | 0xFF000000,
            "color2": color | 0xFF000000, "outline": bool(s.get("outline", False)),
            "drop_shadow": False, "word_wrap": bool(s.get("extents_wrap", False))}


def convertir_fuente(src: dict, origen: str, destino: str, avisos: list[str]) -> None:
    """Convierte in situ una fuente del JSON de escenas al sistema destino."""
    if origen == destino:  # mismo sistema: se conserva todo tal cual
        return
    tipo = src.get("id", "")
    nombre = src.get("name", "?")
    if tipo == "text_gdiplus" and destino != "windows":
        src["settings"] = _texto_gdi_a_ft2(src.get("settings", {}))
        src["id"], src["versioned_id"] = "text_ft2_source", "text_ft2_source_v2"
        avisos.append(f"Texto '{nombre}': GDI+ → FreeType 2 (revisa la fuente tipográfica)")
        return
    fam = TIPO_A_FAMILIA.get(tipo)
    if not fam:
        return
    nuevo = FAMILIAS[fam][destino]
    mismo_tipo = nuevo == tipo
    if mismo_tipo and origen == destino:
        return
    if not mismo_tipo:
        src["id"] = src["versioned_id"] = nuevo
    # los ajustes de dispositivo no sirven en otro equipo: valores por defecto
    ajustes = {}
    if nuevo == "screen_capture":
        ajustes["type"] = MAC_SCK_TIPO.get(fam, 0)
    if nuevo in ("pulse_input_capture", "pulse_output_capture", "wasapi_input_capture",
                 "wasapi_output_capture", "coreaudio_input_capture", "coreaudio_output_capture"):
        ajustes["device_id"] = "default"
    src["settings"] = ajustes
    etiqueta = {"camara": "cámara", "pantalla": "captura de pantalla", "ventana": "captura de ventana",
                "mic": "micrófono", "escritorio": "audio del escritorio"}[fam]
    if fam == "camara":
        avisos.append(f"'{nombre}' ({etiqueta}): elige tu cámara en sus propiedades")
    elif fam in ("pantalla", "ventana"):
        avisos.append(f"'{nombre}' ({etiqueta}): elige qué capturar en sus propiedades")
    elif tipo == "alsa_input_capture" or not mismo_tipo:
        avisos.append(f"'{nombre}' ({etiqueta}): usa el dispositivo por defecto")


ENCODERS_POR_SO = {
    # codificadores por hardware que solo existen en ciertos sistemas
    "ffmpeg_vaapi": {"linux"}, "ffmpeg_vaapi_tex": {"linux"}, "obs_vaapi_h264": {"linux"},
    "vaapi": {"linux"}, "obs_nvenc_h264_tex": {"linux", "windows"}, "jim_nvenc": {"windows"},
    "obs_qsv11": {"windows"}, "obs_qsv11_v2": {"windows"}, "amd_amf_h264": {"windows"},
    "h264_texture_amf": {"windows"}, "com.apple.videotoolbox.videoencoder.ave.avc": {"macos"},
    "com.apple.videotoolbox.videoencoder.h264.gva": {"macos"},
    "nvenc": {"linux", "windows"}, "qsv": {"windows"}, "amd": {"windows"}, "apple_h264": {"macos"},
}


RUTAS_GRABACION = (("SimpleOutput", "FilePath"), ("AdvOut", "RecFilePath"), ("AdvOut", "FFFilePath"))


def _ruta_a_token(v: str) -> str:
    """/home/yo/Vídeos/X → {{VIDEOS}}/X ;  /home/yo/Y → {{HOME}}/Y ;  otras, igual."""
    p = Path(v)
    for token, base in (("{{VIDEOS}}", dir_videos()), ("{{HOME}}", Path.home())):
        try:
            rel = p.relative_to(base)
        except ValueError:
            continue
        return token + ("/" + rel.as_posix() if str(rel) != "." else "")
    return v


def _token_a_ruta(v: str) -> Path | None:
    for token, base in (("{{VIDEOS}}", dir_videos()), ("{{HOME}}", Path.home())):
        if v.startswith(token):
            return base / v[len(token):].lstrip("/")
    return Path(v) if v else None


# ───────────────────────────── recorrido de rutas ─────────────────────────────

_RUTA_WIN = re.compile(r"^[A-Za-z]:[\\/]")
_NO_COPIAR = ("/dev/", "/proc/", "/sys/", "/run/", "/usr/share/fonts")


def _parece_ruta(v: str) -> str | None:
    """Devuelve la ruta local (sin file://) si v parece una ruta absoluta a un archivo/carpeta."""
    if not isinstance(v, str) or len(v) > 4096:
        return None
    raw = v[7:] if v.startswith("file://") else v
    if raw.startswith("/") or _RUTA_WIN.match(raw):
        return raw
    return None


def _tam_carpeta(p: Path, limite: int) -> int:
    total = 0
    for r, _, fs in os.walk(p):
        for f in fs:
            try:
                total += os.path.getsize(os.path.join(r, f))
            except OSError:
                pass
            if total > limite:
                return total
    return total


class Recolector:
    """Copia los archivos referenciados a media/ y recuerda la equivalencia de rutas."""

    def __init__(self, media: Path):
        self.media = media
        self.mapa: dict[str, str] = {}      # ruta original → ruta relativa dentro de media/
        self.carpetas: dict[str, str] = {}  # carpeta html original → relativa
        self.faltan: list[str] = []
        self.bytes = 0
        self._n = 0

    def _destino(self, nombre: str) -> str:
        self._n += 1
        limpio = re.sub(r"[^\w.\- ]+", "_", nombre).strip() or "archivo"
        return f"{self._n:03d}-{limpio}"

    def copiar(self, ruta: str) -> str | None:
        if ruta in self.mapa:
            return self.mapa[ruta]
        if ruta.startswith(_NO_COPIAR):
            return None
        p = Path(ruta)
        if not p.exists():
            if p.suffix:  # parece un archivo que ya no existe
                self.faltan.append(ruta)
            return None
        if p.is_file() and p.suffix.lower() in (".html", ".htm"):
            # una página local suele cargar css/js/imágenes de su carpeta: copiarla entera
            carpeta = p.parent
            if carpeta != Path.home() and _tam_carpeta(carpeta, LIMITE_CARPETA_HTML) <= LIMITE_CARPETA_HTML:
                clave = str(carpeta)
                if clave not in self.carpetas:
                    rel = self._destino(carpeta.name)
                    shutil.copytree(carpeta, self.media / rel, dirs_exist_ok=True)
                    self.carpetas[clave] = rel
                    self.bytes += _tam_carpeta(self.media / rel, 1 << 62)
                rel = f"{self.carpetas[clave]}/{p.name}"
                self.mapa[ruta] = rel
                return rel
        if p.is_file():
            rel = self._destino(p.name)
            shutil.copy2(p, self.media / rel)
            self.bytes += p.stat().st_size
        elif p.is_dir():
            rel = self._destino(p.name)
            shutil.copytree(p, self.media / rel, dirs_exist_ok=True)
            self.bytes += _tam_carpeta(self.media / rel, 1 << 62)
        else:
            return None
        self.mapa[ruta] = rel
        return rel


def _reescribir(obj, fn):
    """Recorre un JSON y sustituye cada cadena s por fn(s) (si devuelve algo distinto de None)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str):
                n = fn(v)
                if n is not None:
                    obj[k] = n
            else:
                _reescribir(v, fn)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            if isinstance(v, str):
                n = fn(v)
                if n is not None:
                    obj[i] = n
            else:
                _reescribir(v, fn)


def _fuentes(coleccion: dict):
    for s in coleccion.get("sources", []):
        yield s
    for s in coleccion.get("groups", []):
        yield s
    for k, v in coleccion.items():
        if re.match(r"^(DesktopAudioDevice|AuxAudioDevice)\d$", k) and isinstance(v, dict):
            yield v


# ───────────────────────────── EXPORTAR ─────────────────────────────


def version_obs(cfg: Path) -> str | None:
    logs = sorted((cfg / "logs").glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
    for lg in logs[:1]:
        m = re.search(r"OBS (\d+\.\d+\.\d+)", lg.read_text(errors="ignore")[:4000])
        if m:
            return m.group(1)
    return None


def exportar(destino: str | None, config: str | None = None, colecciones: list[str] | None = None,
             perfiles: list[str] | None = None, incluir_claves: bool = False, comprimir: bool = False,
             sin_media: bool = False) -> dict:
    cfg = dir_config(config)
    escenas_dir, perfiles_dir = cfg / "basic/scenes", cfg / "basic/profiles"
    if not escenas_dir.is_dir():
        raise RuntimeError(f"No encuentro la configuración de OBS en {cfg}")

    fecha = _dt.datetime.now().strftime("%Y-%m-%d_%H-%M")
    base = Path(destino).expanduser() if destino else Path.cwd() / f"obs-export-{fecha}"
    if base.suffix.lower() == ".zip":
        comprimir, base = True, base.with_suffix("")
    if base.exists() and any(base.iterdir()):
        raise RuntimeError(f"La carpeta {base} ya existe y no está vacía")
    trabajo = Path(tempfile.mkdtemp(prefix="obs-export-")) / base.name if comprimir else base
    (trabajo / "scenes").mkdir(parents=True, exist_ok=True)
    (trabajo / "profiles").mkdir(exist_ok=True)
    (trabajo / "media").mkdir(exist_ok=True)
    rec = Recolector(trabajo / "media")
    origen = sistema_actual()

    # colecciones de escenas
    info_col = []
    for f in sorted(escenas_dir.glob("*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        nombre = data.get("name", f.stem)
        if colecciones and nombre not in colecciones and f.stem not in colecciones:
            continue
        if not sin_media:
            def cambiar(v):
                r = _parece_ruta(v)
                if r is None:
                    return None
                rel = rec.copiar(r)
                if rel is None:
                    return None
                return ("file://" if v.startswith("file://") else "") + f"{TOKEN}/{rel}"
            _reescribir(data, cambiar)
        if not incluir_claves:
            for s in _fuentes(data):
                for k in list(s.get("settings", {})):
                    if k.lower() in ("restoretoken",):
                        s["settings"].pop(k)
        (trabajo / "scenes" / f.name).write_text(json.dumps(data, ensure_ascii=False, indent=4),
                                                encoding="utf-8")
        tipos = sorted({s.get("id") for s in _fuentes(data) if s.get("id") != "scene"})
        info_col.append({"nombre": nombre, "archivo": f.name,
                         "escenas": sum(1 for s in data.get("sources", []) if s.get("id") == "scene"),
                         "tipos": tipos})

    # perfiles
    info_per = []
    for d in sorted(p for p in perfiles_dir.iterdir() if p.is_dir()) if perfiles_dir.is_dir() else []:
        ini = d / "basic.ini"
        if not ini.is_file():
            continue
        nombre = leer_ini(ini).get("General", "Name", fallback=d.name)
        if perfiles and nombre not in perfiles and d.name not in perfiles:
            continue
        dst = trabajo / "profiles" / d.name
        shutil.copytree(d, dst)
        svc = dst / "service.json"
        if svc.is_file() and not incluir_claves:
            try:
                sj = json.loads(svc.read_text(encoding="utf-8"))
                for k in ("key", "password", "bearer_token"):
                    if sj.get("settings", {}).get(k):
                        sj["settings"][k] = ""
                svc.write_text(json.dumps(sj, ensure_ascii=False, indent=4), encoding="utf-8")
            except (ValueError, OSError):
                svc.unlink()
        cp = leer_ini(dst / "basic.ini")
        for sec, key in RUTAS_GRABACION:
            if cp.has_option(sec, key):
                cp.set(sec, key, _ruta_a_token(cp.get(sec, key)))
        escribir_ini(cp, dst / "basic.ini")
        info_per.append({"nombre": nombre, "carpeta": d.name,
                         "lienzo": f"{cp.get('Video', 'BaseCX', fallback='?')}x"
                                   f"{cp.get('Video', 'BaseCY', fallback='?')}"})

    actual = {}
    for ini in ("user.ini", "global.ini"):
        if (cfg / ini).is_file():
            cp = leer_ini(cfg / ini)
            if cp.has_section("Basic"):
                actual = {"perfil": cp.get("Basic", "Profile", fallback=None),
                          "coleccion": cp.get("Basic", "SceneCollection", fallback=None)}
                break

    manifest = {
        "formato": FORMATO, "creado": _dt.datetime.now().isoformat(timespec="seconds"),
        "origen": {"sistema": origen, "plataforma": platform.platform(), "obs": version_obs(cfg)},
        "incluye_claves": incluir_claves, "activos": actual,
        "colecciones": info_col, "perfiles": info_per,
        "media": {"archivos": len(rec.mapa), "bytes": rec.bytes, "no_encontrados": rec.faltan},
    }
    (trabajo / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
    (trabajo / "LEEME.txt").write_text(LEEME.format(
        n_col=len(info_col), n_per=len(info_per), n_media=len(rec.mapa),
        claves="SÍ incluye" if incluir_claves else "NO incluye"), encoding="utf-8")

    final = trabajo
    if comprimir:
        final = Path(shutil.make_archive(str(base), "zip", trabajo.parent, trabajo.name))
        shutil.rmtree(trabajo.parent)
    manifest["ruta"] = str(final)
    return manifest


LEEME = """Exportación de OBS Studio hecha con obs-control
==============================================

Contiene {n_col} colección(es) de escenas, {n_per} perfil(es) y {n_media} archivo(s)
multimedia. {claves} claves de emisión ni tokens.

Para importarla en otro equipo (Linux, Windows o macOS):

  1. Cierra OBS.
  2. pip install "git+https://github.com/AndresFelipe077/agent-tools.git#subdirectory=obs-control"
  3. obs-control importar <esta carpeta o el .zip>
  4. Abre OBS y elige el perfil y la colección en los menús "Perfil" y
     "Colección de escenas" (o usa --activar al importar).

Las cámaras, capturas de pantalla y micrófonos se adaptan al sistema nuevo, pero
tendrás que elegir el dispositivo en sus propiedades la primera vez.
"""


# ───────────────────────────── IMPORTAR ─────────────────────────────


def _nombre_libre(nombre: str, usados: set[str]) -> str:
    if nombre not in usados:
        return nombre
    i = 2
    while f"{nombre} ({i})" in usados:
        i += 1
    return f"{nombre} ({i})"


def _archivo_seguro(nombre: str) -> str:
    """Nombre de archivo/carpeta como lo genera OBS (sin caracteres conflictivos)."""
    return re.sub(r'[\\/:*?"<>|\s]+', "_", nombre).strip("_") or "importado"


def importar(origen_paquete: str, config: str | None = None, media_dir: str | None = None,
             activar: bool = False, forzar: bool = False, sistema_destino: str | None = None,
             sobrescribir: bool = False) -> dict:
    destino_so = sistema_destino or sistema_actual()
    cfg = dir_config(config)
    if not forzar and config is None and not os.environ.get("OBS_CONFIG_DIR") and obs_abierto():
        raise RuntimeError("OBS está abierto: ciérralo antes de importar (si no, lo sobrescribirá "
                           "al salir). Usa --forzar si sabes lo que haces.")

    src = Path(origen_paquete).expanduser()
    tmp = None
    if src.is_file() and src.suffix.lower() == ".zip":
        tmp = Path(tempfile.mkdtemp(prefix="obs-import-"))
        with zipfile.ZipFile(src) as z:
            for m in z.namelist():  # evitar rutas que se salgan de la carpeta
                if m.startswith("/") or ".." in Path(m).parts:
                    raise RuntimeError(f"Ruta no permitida en el zip: {m}")
            z.extractall(tmp)
        hijos = [p for p in tmp.iterdir() if p.is_dir()]
        src = hijos[0] if len(hijos) == 1 and not (tmp / "manifest.json").exists() else tmp
    try:
        manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("formato", 0) > FORMATO:
            raise RuntimeError("Este paquete es de una versión más nueva de obs-control; actualízalo")
        origen_so = manifest["origen"]["sistema"]

        # 1) multimedia
        nombre_paquete = src.name if src.name.startswith("obs-export") else "obs-import"
        media = Path(media_dir).expanduser() if media_dir else Path.home() / "OBS-media" / nombre_paquete
        if (src / "media").is_dir() and any((src / "media").iterdir()):
            shutil.copytree(src / "media", media, dirs_exist_ok=True)
        media_str = media.resolve().as_posix()  # OBS acepta "/" también en Windows

        (cfg / "basic/scenes").mkdir(parents=True, exist_ok=True)
        (cfg / "basic/profiles").mkdir(parents=True, exist_ok=True)
        avisos: list[str] = []
        res_col, res_per = [], []

        # 2) colecciones
        existentes = {}
        for f in (cfg / "basic/scenes").glob("*.json"):
            try:
                existentes[json.loads(f.read_text(encoding="utf-8")).get("name", f.stem)] = f
            except ValueError:
                existentes[f.stem] = f
        for f in sorted((src / "scenes").glob("*.json")):
            data = json.loads(f.read_text(encoding="utf-8"))
            nombre = data.get("name", f.stem)
            if nombre in existentes and sobrescribir:
                destino_f = existentes[nombre]
                shutil.copy2(destino_f, destino_f.with_suffix(".json.antes-de-importar"))
            else:
                nombre = _nombre_libre(nombre, set(existentes))
                destino_f = cfg / "basic/scenes" / f"{_archivo_seguro(nombre)}.json"
                while destino_f.exists():
                    destino_f = destino_f.with_name(destino_f.stem + "_" + ".json")
            data["name"] = nombre
            _reescribir(data, lambda v: v.replace(TOKEN, media_str) if TOKEN in v else None)
            av: list[str] = []
            for s in _fuentes(data):
                convertir_fuente(s, origen_so, destino_so, av)
            avisos += [f"[{nombre}] {a}" for a in av]
            destino_f.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
            existentes[nombre] = destino_f
            res_col.append({"nombre": nombre, "archivo": destino_f.name})

        # 3) perfiles
        usados = {}
        for d in (cfg / "basic/profiles").iterdir():
            if (d / "basic.ini").is_file():
                usados[leer_ini(d / "basic.ini").get("General", "Name", fallback=d.name)] = d
        videos = dir_videos().as_posix()
        for d in sorted(p for p in (src / "profiles").iterdir() if p.is_dir()):
            cp = leer_ini(d / "basic.ini")
            nombre = cp.get("General", "Name", fallback=d.name)
            if nombre in usados and sobrescribir:
                dst = usados[nombre]
                shutil.copytree(dst, dst.with_name(dst.name + ".antes-de-importar"), dirs_exist_ok=True)
            else:
                nombre = _nombre_libre(nombre, set(usados))
                dst = cfg / "basic/profiles" / _archivo_seguro(nombre)
                while dst.exists():
                    dst = dst.with_name(dst.name + "_")
            shutil.copytree(d, dst, dirs_exist_ok=True)
            cp = leer_ini(dst / "basic.ini")
            if not cp.has_section("General"):
                cp.add_section("General")
            cp.set("General", "Name", nombre)
            # carpetas de grabación: {{VIDEOS}}/{{HOME}} → las del equipo nuevo
            for sec, key in RUTAS_GRABACION:
                if not cp.has_option(sec, key):
                    continue
                ruta = _token_a_ruta(cp.get(sec, key))
                if ruta is None or not ruta.parent.is_dir():
                    ruta = Path(videos)
                try:
                    ruta.mkdir(parents=True, exist_ok=True)
                except OSError:
                    ruta = Path(videos)
                cp.set(sec, key, ruta.as_posix())
            # codificadores por hardware que no existen en este sistema → software
            for sec, key, alt in (("SimpleOutput", "StreamEncoder", "x264"),
                                  ("SimpleOutput", "RecEncoder", "x264"),
                                  ("AdvOut", "Encoder", "obs_x264"),
                                  ("AdvOut", "RecEncoder", "none")):
                v = cp.get(sec, key, fallback=None)
                if v and v in ENCODERS_POR_SO and destino_so not in ENCODERS_POR_SO[v]:
                    cp.set(sec, key, alt)
                    avisos.append(f"[perfil {nombre}] codificador {v} no existe aquí → {alt}")
            # en Linux el audio de monitorización usa otros ids
            if origen_so != destino_so and cp.has_section("Audio"):
                cp.set("Audio", "MonitoringDeviceId", "default")
                cp.remove_option("Audio", "MonitoringDeviceName")
            escribir_ini(cp, dst / "basic.ini")
            usados[nombre] = dst
            res_per.append({"nombre": nombre, "carpeta": dst.name})

        # 4) activar lo importado
        if activar and (res_col or res_per):
            ini = cfg / "user.ini" if (cfg / "user.ini").exists() or not (cfg / "global.ini").exists() \
                else cfg / "global.ini"
            cp = leer_ini(ini) if ini.exists() else configparser.ConfigParser(interpolation=None)
            cp.optionxform = str
            if not cp.has_section("Basic"):
                cp.add_section("Basic")
            act = manifest.get("activos", {})
            col = next((c for c in res_col if c["nombre"].startswith(act.get("coleccion") or "\0")),
                       res_col[0] if res_col else None)
            per = next((p for p in res_per if p["nombre"].startswith(act.get("perfil") or "\0")),
                       res_per[0] if res_per else None)
            if col:
                cp.set("Basic", "SceneCollection", col["nombre"])
                cp.set("Basic", "SceneCollectionFile", col["archivo"])
            if per:
                cp.set("Basic", "Profile", per["nombre"])
                cp.set("Basic", "ProfileDir", per["carpeta"])
            escribir_ini(cp, ini)

        return {"config": str(cfg), "media": media_str, "origen": origen_so, "destino": destino_so,
                "colecciones": res_col, "perfiles": res_per, "avisos": avisos,
                "activado": bool(activar)}
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
