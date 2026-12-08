"""obs-control — controla OBS Studio en directo vía obs-websocket.

La contraseña se lee de la config de OBS (no se guarda en ningún otro sitio).
Variables opcionales: OBS_HOST (def. localhost), OBS_PORT, OBS_PASSWORD.
"""
import json
import os
import sys
import time
from pathlib import Path

import click

from . import portable


def config_websocket() -> Path:
    return portable.dir_config() / "plugin_config/obs-websocket/config.json"


def conectar():
    import logging

    import obsws_python as obs

    logging.getLogger("obsws_python").setLevel(logging.CRITICAL + 1)

    cfg = {}
    if config_websocket().exists():
        cfg = json.loads(config_websocket().read_text(encoding="utf-8"))
    host = os.environ.get("OBS_HOST", "localhost")
    port = int(os.environ.get("OBS_PORT", cfg.get("server_port", 4455)))
    password = os.environ.get("OBS_PASSWORD")
    if password is None:
        password = cfg.get("server_password", "") if cfg.get("auth_required", True) else ""
    try:
        return obs.ReqClient(host=host, port=port, password=password, timeout=5)
    except Exception as e:  # noqa: BLE001
        msg = f"No puedo conectar con OBS en {host}:{port} ({e.__class__.__name__}: {e})."
        if not cfg.get("server_enabled", False):
            msg += ("\nEl servidor WebSocket está desactivado: en OBS ve a "
                    "Herramientas → Ajustes del servidor WebSocket → Activar.")
        else:
            msg += "\n¿Está OBS abierto?"
        raise click.ClickException(msg)


def salida(ctx, datos, texto):
    if ctx.obj["json"]:
        click.echo(json.dumps(datos, ensure_ascii=False, indent=2))
    else:
        click.echo(texto)


def buscar(nombre, opciones, que):
    """Coincidencia exacta, luego sin mayúsculas, luego por prefijo/subcadena."""
    if nombre in opciones:
        return nombre
    low = nombre.lower()
    for metodo in (lambda o: o.lower() == low,
                   lambda o: o.lower().startswith(low),
                   lambda o: low in o.lower()):
        hits = [o for o in opciones if metodo(o)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise click.ClickException(f"'{nombre}' es ambiguo entre {que}: {', '.join(hits)}")
    raise click.ClickException(f"No existe {que[:-1]} '{nombre}'. Disponibles: {', '.join(opciones)}")


def nombres_audio(cl):
    entradas = [i["inputName"] for i in cl.get_input_list().inputs]
    con_audio = []
    for n in entradas:
        try:
            cl.get_input_mute(n)
            con_audio.append(n)
        except Exception:  # noqa: BLE001  (fuentes sin audio)
            pass
    return con_audio


@click.group()
@click.option("--json", "as_json", is_flag=True, help="Salida en JSON")
@click.pass_context
def cli(ctx, as_json):
    """Control de OBS Studio en directo."""
    ctx.obj = {"json": as_json}


@cli.command()
@click.pass_context
def estado(ctx):
    """Resumen: escena actual, grabación, directo, cámara virtual."""
    cl = conectar()
    v = cl.get_version()
    rec = cl.get_record_status()
    st = cl.get_stream_status()
    esc = cl.get_scene_list().current_program_scene_name
    try:
        vc = cl.get_virtual_cam_status().output_active
    except Exception:  # noqa: BLE001
        vc = None
    datos = {
        "obs": v.obs_version, "escena": esc,
        "grabando": rec.output_active, "pausado": rec.output_paused,
        "tiempo_grabacion": rec.output_timecode if rec.output_active else None,
        "en_directo": st.output_active,
        "tiempo_directo": st.output_timecode if st.output_active else None,
        "camara_virtual": vc,
    }
    grab = "no"
    if rec.output_active:
        grab = f"sí ({rec.output_timecode})" + (" — PAUSADO" if rec.output_paused else "")
    texto = (f"OBS {v.obs_version}\n"
             f"  Escena:         {esc}\n"
             f"  Grabando:       {grab}\n"
             f"  En directo:     {'sí (' + st.output_timecode + ')' if st.output_active else 'no'}\n"
             f"  Cámara virtual: {'sí' if vc else 'no'}")
    salida(ctx, datos, texto)


@cli.command()
@click.argument("accion", type=click.Choice(["iniciar", "parar", "pausar", "reanudar", "alternar"]))
@click.pass_context
def grabar(ctx, accion):
    """Grabación: iniciar | parar | pausar | reanudar | alternar."""
    cl = conectar()
    if accion == "iniciar":
        cl.start_record()
        salida(ctx, {"ok": True}, "● Grabando")
    elif accion == "parar":
        r = cl.stop_record()
        ruta = getattr(r, "output_path", None)
        salida(ctx, {"ok": True, "archivo": ruta}, f"■ Grabación guardada en: {ruta}")
    elif accion == "pausar":
        cl.pause_record()
        salida(ctx, {"ok": True}, "❚❚ Grabación en pausa")
    elif accion == "reanudar":
        cl.resume_record()
        salida(ctx, {"ok": True}, "● Grabación reanudada")
    else:
        cl.toggle_record()
        time.sleep(0.3)
        act = cl.get_record_status().output_active
        salida(ctx, {"ok": True, "grabando": act}, "● Grabando" if act else "■ Grabación parada")


@cli.command()
@click.argument("accion", type=click.Choice(["iniciar", "parar"]))
@click.pass_context
def directo(ctx, accion):
    """Emisión en directo: iniciar | parar."""
    cl = conectar()
    (cl.start_stream if accion == "iniciar" else cl.stop_stream)()
    salida(ctx, {"ok": True}, "📡 En directo" if accion == "iniciar" else "■ Directo terminado")


@cli.command()
@click.pass_context
def escenas(ctx):
    """Lista las escenas (★ = la activa)."""
    cl = conectar()
    r = cl.get_scene_list()
    nombres = [s["sceneName"] for s in reversed(r.scenes)]
    texto = "\n".join(("★ " if n == r.current_program_scene_name else "  ") + n for n in nombres)
    salida(ctx, {"actual": r.current_program_scene_name, "escenas": nombres}, texto)


@cli.command()
@click.argument("nombre")
@click.pass_context
def escena(ctx, nombre):
    """Cambia a una escena (vale el nombre parcial)."""
    cl = conectar()
    nombres = [s["sceneName"] for s in cl.get_scene_list().scenes]
    n = buscar(nombre, nombres, "escenas")
    cl.set_current_program_scene(n)
    salida(ctx, {"ok": True, "escena": n}, f"→ Escena: {n}")


@cli.command()
@click.argument("escena_nombre", required=False)
@click.pass_context
def fuentes(ctx, escena_nombre):
    """Fuentes de una escena (por defecto la activa) y si están visibles."""
    cl = conectar()
    r = cl.get_scene_list()
    nombres = [s["sceneName"] for s in r.scenes]
    esc = buscar(escena_nombre, nombres, "escenas") if escena_nombre else r.current_program_scene_name
    items = cl.get_scene_item_list(esc).scene_items
    datos = [{"fuente": i["sourceName"], "visible": i["sceneItemEnabled"], "id": i["sceneItemId"]}
             for i in reversed(items)]
    texto = f"Escena: {esc}\n" + "\n".join(
        f"  {'👁 ' if d['visible'] else '🚫'} {d['fuente']}" for d in datos)
    salida(ctx, {"escena": esc, "fuentes": datos}, texto)


@cli.command()
@click.argument("fuente")
@click.argument("estado_", metavar="[mostrar|ocultar|alternar]", default="alternar",
                type=click.Choice(["mostrar", "ocultar", "alternar"]))
@click.option("--escena", "escena_nombre", help="Escena (por defecto la activa)")
@click.pass_context
def ver(ctx, fuente, estado_, escena_nombre):
    """Muestra u oculta una fuente en la escena."""
    cl = conectar()
    r = cl.get_scene_list()
    esc = (buscar(escena_nombre, [s["sceneName"] for s in r.scenes], "escenas")
           if escena_nombre else r.current_program_scene_name)
    items = cl.get_scene_item_list(esc).scene_items
    n = buscar(fuente, [i["sourceName"] for i in items], "fuentes")
    item = next(i for i in items if i["sourceName"] == n)
    nuevo = {"mostrar": True, "ocultar": False}.get(estado_, not item["sceneItemEnabled"])
    cl.set_scene_item_enabled(esc, item["sceneItemId"], nuevo)
    salida(ctx, {"ok": True, "fuente": n, "visible": nuevo},
           f"{'👁 Visible' if nuevo else '🚫 Oculta'}: {n}")


@cli.command()
@click.pass_context
def audios(ctx):
    """Entradas de audio con volumen y si están silenciadas."""
    cl = conectar()
    datos = []
    for n in nombres_audio(cl):
        m = cl.get_input_mute(n).input_muted
        db = cl.get_input_volume(n).input_volume_db
        datos.append({"entrada": n, "silenciado": m, "volumen_db": round(db, 1)})
    texto = "\n".join(f"  {'🔇' if d['silenciado'] else '🔊'} {d['entrada']}  ({d['volumen_db']} dB)"
                      for d in datos) or "(sin entradas de audio)"
    salida(ctx, datos, texto)


@cli.command()
@click.argument("entrada")
@click.argument("estado_", metavar="[si|no|alternar]", default="alternar",
                type=click.Choice(["si", "no", "alternar"]))
@click.pass_context
def silenciar(ctx, entrada, estado_):
    """Silencia una entrada de audio (si | no | alternar)."""
    cl = conectar()
    n = buscar(entrada, nombres_audio(cl), "entradas")
    if estado_ == "alternar":
        cl.toggle_input_mute(n)
    else:
        cl.set_input_mute(n, estado_ == "si")
    m = cl.get_input_mute(n).input_muted
    salida(ctx, {"ok": True, "entrada": n, "silenciado": m}, f"{'🔇 Silenciado' if m else '🔊 Activo'}: {n}")


@cli.command()
@click.argument("entrada")
@click.argument("db", type=float)
@click.pass_context
def volumen(ctx, entrada, db):
    """Fija el volumen de una entrada en dB (0 = máximo, -100 = mudo)."""
    cl = conectar()
    n = buscar(entrada, nombres_audio(cl), "entradas")
    cl.set_input_volume(n, vol_db=max(-100.0, min(26.0, db)))
    salida(ctx, {"ok": True, "entrada": n, "volumen_db": db}, f"🔊 {n}: {db} dB")


@cli.command()
@click.argument("ruta", required=False, type=click.Path(dir_okay=False))
@click.option("--escena", "escena_nombre", help="Escena a capturar (def.: la activa); no cambia la escena")
@click.pass_context
def captura(ctx, ruta, escena_nombre):
    """Guarda una captura PNG de una escena."""
    cl = conectar()
    esc = escena_o_actual(cl, escena_nombre)
    vs = cl.get_video_settings()
    if not ruta:
        carpeta = Path.home() / "Imágenes"
        if not carpeta.is_dir():
            carpeta = Path.home() / "Pictures"
        carpeta.mkdir(exist_ok=True)
        ruta = str(carpeta / time.strftime("obs-%Y%m%d-%H%M%S.png"))
    ruta = str(Path(ruta).expanduser().resolve())
    cl.save_source_screenshot(esc, "png", ruta, vs.output_width, vs.output_height, -1)
    salida(ctx, {"ok": True, "archivo": ruta}, f"📸 Captura guardada en: {ruta}")


@cli.command()
@click.argument("accion", type=click.Choice(["iniciar", "parar"]))
@click.pass_context
def camara(ctx, accion):
    """Cámara virtual (para usar OBS como webcam en Meet/Zoom)."""
    cl = conectar()
    (cl.start_virtual_cam if accion == "iniciar" else cl.stop_virtual_cam)()
    salida(ctx, {"ok": True}, "🎥 Cámara virtual activa" if accion == "iniciar" else "■ Cámara virtual parada")


@cli.command()
@click.argument("accion", type=click.Choice(["iniciar", "parar", "guardar"]))
@click.pass_context
def replay(ctx, accion):
    """Búfer de repetición: iniciar | parar | guardar (los últimos segundos)."""
    cl = conectar()
    {"iniciar": cl.start_replay_buffer, "parar": cl.stop_replay_buffer,
     "guardar": cl.save_replay_buffer}[accion]()
    salida(ctx, {"ok": True}, {"iniciar": "⏺ Búfer de repetición activo",
                               "parar": "■ Búfer parado",
                               "guardar": "💾 Repetición guardada"}[accion])


# ───────────────────────── construcción de escenas ─────────────────────────

TIPOS = {
    "pantalla": "pipewire-screen-capture-source",
    "ventana": "pipewire-screen-capture-source",
    "camara": "v4l2_input",
    "mic": "pulse_input_capture",
    "audio-escritorio": "pulse_output_capture",
    "imagen": "image_source",
    "video": "ffmpeg_source",
    "texto": "text_ft2_source_v2",
    "color": "color_source_v3",
    "navegador": "browser_source",
}


def lienzo(cl):
    v = cl.get_video_settings()
    return v.base_width, v.base_height


def color_obs(hexcolor):
    """'#RRGGBB' o '#AARRGGBB' → entero ABGR que usa OBS."""
    h = hexcolor.lstrip("#")
    if len(h) == 6:
        h = "ff" + h
    a, r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4, 6))
    return (a << 24) | (b << 16) | (g << 8) | r


def par(txt, nombre):
    try:
        a, b = (float(x) for x in txt.split(","))
        return a, b
    except ValueError:
        raise click.BadParameter(f"{nombre} debe ser 'a,b' (p. ej. 0,960)")


def escena_o_actual(cl, nombre):
    r = cl.get_scene_list()
    if not nombre:
        return r.current_program_scene_name
    return buscar(nombre, [s["sceneName"] for s in r.scenes], "escenas")


def item_de(cl, esc, fuente):
    items = cl.get_scene_item_list(esc).scene_items
    n = buscar(fuente, [i["sourceName"] for i in items], "fuentes")
    return next(i for i in items if i["sourceName"] == n)


def aplicar_colocacion(cl, esc, item_id, ajustar, pos, tam):
    """ajustar: llenar (cubre y recorta) | encajar (cabe entero) | estirar | ninguno."""
    W, H = lienzo(cl)
    x, y = par(pos, "--pos") if pos else (0.0, 0.0)
    w, h = par(tam, "--tam") if tam else (W - x, H - y)
    tipos = {"llenar": "OBS_BOUNDS_SCALE_OUTER", "encajar": "OBS_BOUNDS_SCALE_INNER",
             "estirar": "OBS_BOUNDS_STRETCH", "ninguno": "OBS_BOUNDS_NONE"}
    t = {"positionX": x, "positionY": y, "alignment": 5, "rotation": 0.0,
         "cropLeft": 0, "cropRight": 0, "cropTop": 0, "cropBottom": 0,
         "boundsType": tipos[ajustar], "boundsAlignment": 0}
    if ajustar != "ninguno":
        t.update({"boundsWidth": max(1.0, w), "boundsHeight": max(1.0, h),
                  "cropToBounds": ajustar == "llenar"})
    else:
        t.update({"scaleX": 1.0, "scaleY": 1.0})
    cl.set_scene_item_transform(esc, item_id, t)


OPC_COLOCAR = [
    click.option("--ajustar", type=click.Choice(["llenar", "encajar", "estirar", "ninguno"]),
                 default="encajar", show_default=True,
                 help="llenar = cubre la zona recortando; encajar = cabe entero"),
    click.option("--pos", help="Esquina superior izquierda 'x,y' en píxeles del lienzo"),
    click.option("--tam", help="Tamaño de la zona 'ancho,alto' (def.: hasta el borde)"),
]


def con_colocar(f):
    for o in reversed(OPC_COLOCAR):
        f = o(f)
    return f


@cli.command("nueva-escena")
@click.argument("nombre")
@click.option("--ir", is_flag=True, help="Cambiar a ella al crearla")
@click.pass_context
def nueva_escena(ctx, nombre, ir):
    """Crea una escena vacía."""
    cl = conectar()
    cl.create_scene(nombre)
    if ir:
        cl.set_current_program_scene(nombre)
    salida(ctx, {"ok": True, "escena": nombre}, f"✚ Escena creada: {nombre}")


@cli.command("borrar-escena")
@click.argument("nombre")
@click.option("--si", is_flag=True, help="Confirmar el borrado")
@click.pass_context
def borrar_escena(ctx, nombre, si):
    """Borra una escena (requiere --si)."""
    cl = conectar()
    n = escena_o_actual(cl, nombre)
    if not si:
        raise click.ClickException(f"Para borrar '{n}' repite el comando con --si")
    cl.remove_scene(n)
    salida(ctx, {"ok": True, "borrada": n}, f"✖ Escena borrada: {n}")


@cli.command()
@click.argument("tipo", type=click.Choice(sorted(TIPOS)))
@click.argument("nombre")
@click.option("--escena", "escena_nombre", help="Escena destino (def.: la activa)")
@click.option("--texto", help="Para tipo texto: el contenido")
@click.option("--tamano-letra", type=int, default=96, show_default=True)
@click.option("--color", default="#ffffff", show_default=True, help="Color #RRGGBB (texto o fondo)")
@click.option("--archivo", type=click.Path(exists=True, dir_okay=False), help="Imagen o vídeo")
@click.option("--url", help="Para tipo navegador")
@click.option("-s", "--ajuste", "ajustes", multiple=True, help="Ajuste extra clave=valor")
@con_colocar
@click.pass_context
def crear(ctx, tipo, nombre, escena_nombre, texto, tamano_letra, color, archivo, url, ajustes,
          ajustar, pos, tam):
    """Crea una fuente NUEVA en una escena (pantalla, camara, texto, color, imagen...)."""
    cl = conectar()
    esc = escena_o_actual(cl, escena_nombre)
    W, H = lienzo(cl)
    s = {}
    if tipo == "texto":
        s = {"text": texto or nombre, "color1": color_obs(color), "color2": color_obs(color),
             "font": {"face": "Sans Serif", "size": tamano_letra, "style": "Bold", "flags": 1},
             "outline": False, "drop_shadow": True}
    elif tipo == "color":
        s = {"color": color_obs(color), "width": W, "height": H}
    elif tipo in ("imagen", "video"):
        if not archivo:
            raise click.UsageError("Falta --archivo")
        s = {"file" if tipo == "imagen" else "local_file": str(Path(archivo).resolve())}
        if tipo == "video":
            s["looping"] = True
    elif tipo == "navegador":
        s = {"url": url or "about:blank", "width": W, "height": H}
    elif tipo == "ventana":
        s = {"ShowCursor": True}
    for kv in ajustes:
        k, _, v = kv.partition("=")
        try:
            s[k] = json.loads(v)
        except json.JSONDecodeError:
            s[k] = v
    r = cl.create_input(esc, nombre, TIPOS[tipo], s, True)
    if tipo not in ("mic", "audio-escritorio"):
        if tipo == "texto" and not (pos or tam):
            ajustar = "ninguno"
        aplicar_colocacion(cl, esc, r.scene_item_id, ajustar, pos, tam)
    extra = ""
    if tipo in ("pantalla", "ventana"):
        extra = "\n  (Wayland: OBS te pedirá elegir la pantalla/ventana; hazlo en su ventana)"
    salida(ctx, {"ok": True, "escena": esc, "fuente": nombre},
           f"✚ {tipo} '{nombre}' creada en '{esc}'{extra}")


@cli.command()
@click.argument("fuente")
@click.option("--escena", "escena_nombre", help="Escena destino (def.: la activa)")
@con_colocar
@click.pass_context
def reusar(ctx, fuente, escena_nombre, ajustar, pos, tam):
    """Añade una fuente que YA existe (p. ej. tu cámara) a otra escena."""
    cl = conectar()
    esc = escena_o_actual(cl, escena_nombre)
    todas = [i["inputName"] for i in cl.get_input_list().inputs]
    todas += [s["sceneName"] for s in cl.get_scene_list().scenes]
    n = buscar(fuente, todas, "fuentes")
    r = cl.create_scene_item(esc, n, True)
    aplicar_colocacion(cl, esc, r.scene_item_id, ajustar, pos, tam)
    salida(ctx, {"ok": True, "escena": esc, "fuente": n}, f"✚ '{n}' añadida a '{esc}'")


@cli.command()
@click.argument("fuente")
@click.option("--escena", "escena_nombre", help="Escena (def.: la activa)")
@con_colocar
@click.pass_context
def colocar(ctx, fuente, escena_nombre, ajustar, pos, tam):
    """Mueve/redimensiona una fuente. Sin --pos/--tam ocupa todo el lienzo."""
    cl = conectar()
    esc = escena_o_actual(cl, escena_nombre)
    it = item_de(cl, esc, fuente)
    aplicar_colocacion(cl, esc, it["sceneItemId"], ajustar, pos, tam)
    salida(ctx, {"ok": True}, f"⤢ '{it['sourceName']}' colocada ({ajustar}) en '{esc}'")


@cli.command()
@click.argument("fuente")
@click.argument("posicion", type=click.Choice(["arriba", "abajo"]))
@click.option("--escena", "escena_nombre", help="Escena (def.: la activa)")
@click.pass_context
def capa(ctx, fuente, posicion, escena_nombre):
    """Lleva una fuente al frente (arriba) o al fondo (abajo)."""
    cl = conectar()
    esc = escena_o_actual(cl, escena_nombre)
    it = item_de(cl, esc, fuente)
    n = len(cl.get_scene_item_list(esc).scene_items)
    cl.set_scene_item_index(esc, it["sceneItemId"], n - 1 if posicion == "arriba" else 0)
    salida(ctx, {"ok": True}, f"↕ '{it['sourceName']}' al {'frente' if posicion == 'arriba' else 'fondo'}")


@cli.command()
@click.argument("fuente")
@click.option("--escena", "escena_nombre", help="Escena (def.: la activa)")
@click.pass_context
def quitar(ctx, fuente, escena_nombre):
    """Quita una fuente de una escena (no la borra de las demás)."""
    cl = conectar()
    esc = escena_o_actual(cl, escena_nombre)
    it = item_de(cl, esc, fuente)
    cl.remove_scene_item(esc, it["sceneItemId"])
    salida(ctx, {"ok": True}, f"✖ '{it['sourceName']}' quitada de '{esc}'")


@cli.command("cambiar-texto")
@click.argument("fuente")
@click.argument("texto")
@click.pass_context
def cambiar_texto(ctx, fuente, texto):
    """Cambia el contenido de una fuente de texto."""
    cl = conectar()
    n = buscar(fuente, [i["inputName"] for i in cl.get_input_list("text_ft2_source_v2").inputs],
               "textos")
    cl.set_input_settings(n, {"text": texto}, True)
    salida(ctx, {"ok": True}, f"✎ '{n}': {texto}")


# ───────────────────────── perfiles, colecciones y lienzo ─────────────────────────

@cli.command()
@click.pass_context
def colecciones(ctx):
    """Lista las colecciones de escenas (★ = la activa)."""
    cl = conectar()
    r = cl.get_scene_collection_list()
    texto = "\n".join(("★ " if n == r.current_scene_collection_name else "  ") + n
                      for n in r.scene_collections)
    salida(ctx, {"actual": r.current_scene_collection_name, "colecciones": r.scene_collections}, texto)


@cli.command()
@click.argument("nombre")
@click.option("--crear", is_flag=True, help="Crearla si no existe")
@click.pass_context
def coleccion(ctx, nombre, crear):
    """Cambia a otra colección de escenas (o la crea con --crear)."""
    cl = conectar()
    lista = cl.get_scene_collection_list().scene_collections
    if crear and nombre not in lista:
        cl.create_scene_collection(nombre)
        n = nombre
    else:
        n = buscar(nombre, lista, "colecciones")
        cl.set_current_scene_collection(n)
    time.sleep(1.5)
    salida(ctx, {"ok": True, "coleccion": n}, f"🗂 Colección: {n}")


@cli.command()
@click.pass_context
def perfiles(ctx):
    """Lista los perfiles (★ = el activo)."""
    cl = conectar()
    r = cl.get_profile_list()
    texto = "\n".join(("★ " if n == r.current_profile_name else "  ") + n for n in r.profiles)
    salida(ctx, {"actual": r.current_profile_name, "perfiles": r.profiles}, texto)


@cli.command()
@click.argument("nombre")
@click.option("--crear", is_flag=True, help="Crearlo si no existe")
@click.pass_context
def perfil(ctx, nombre, crear):
    """Cambia de perfil (resolución, salida, audio...). --crear si no existe."""
    cl = conectar()
    lista = cl.get_profile_list().profiles
    if crear and nombre not in lista:
        cl.create_profile(nombre)
        n = nombre
    else:
        n = buscar(nombre, lista, "perfiles")
        cl.set_current_profile(n)
    time.sleep(1.0)
    salida(ctx, {"ok": True, "perfil": n}, f"👤 Perfil: {n}")


@cli.command("lienzo")
@click.argument("resolucion", required=False)
@click.option("--fps", type=int, help="Fotogramas por segundo")
@click.pass_context
def lienzo_cmd(ctx, resolucion, fps):
    """Muestra o cambia la resolución del lienzo, p. ej. 1920x1080."""
    cl = conectar()
    v = cl.get_video_settings()
    if resolucion:
        try:
            w, h = (int(x) for x in resolucion.lower().split("x"))
        except ValueError:
            raise click.BadParameter("usa ANCHOxALTO, p. ej. 1920x1080")
        num, den = (fps, 1) if fps else (v.fps_numerator, v.fps_denominator)
        cl.set_video_settings(num, den, w, h, w, h)
        v = cl.get_video_settings()
    fpsv = round(v.fps_numerator / v.fps_denominator, 2)
    salida(ctx, {"ancho": v.base_width, "alto": v.base_height, "fps": fpsv},
           f"🖼 Lienzo {v.base_width}x{v.base_height} @ {fpsv} fps "
           f"(salida {v.output_width}x{v.output_height})")


# ───────────────────────── exportar / importar configuración ─────────────────────────

def _tam(b):
    for u in ("B", "KB", "MB", "GB"):
        if b < 1024:
            return f"{b:.0f} {u}"
        b /= 1024
    return f"{b:.1f} TB"


@cli.command()
@click.argument("destino", required=False)
@click.option("--zip", "comprimir", is_flag=True, help="Crear un .zip en vez de una carpeta")
@click.option("--coleccion", "colecciones", multiple=True, help="Solo esta colección (repetible)")
@click.option("--perfil", "perfiles", multiple=True, help="Solo este perfil (repetible)")
@click.option("--incluir-claves", is_flag=True,
              help="Incluir clave de emisión y tokens (¡no compartas el paquete!)")
@click.option("--sin-media", is_flag=True, help="No copiar imágenes/vídeos (rutas tal cual)")
@click.option("--config", help="Carpeta de configuración de OBS (autodetectada)")
@click.pass_context
def exportar(ctx, destino, comprimir, colecciones, perfiles, incluir_claves, sin_media, config):
    """Exporta perfiles, colecciones de escenas y sus archivos a una carpeta o .zip.

    No necesita OBS abierto. El paquete se importa en Linux, Windows o macOS.
    """
    if portable.obs_abierto() and not ctx.obj["json"]:
        click.echo("ℹ OBS está abierto: se exporta lo último que OBS guardó en disco.", err=True)
    try:
        m = portable.exportar(destino, config, list(colecciones) or None, list(perfiles) or None,
                              incluir_claves, comprimir, sin_media)
    except RuntimeError as e:
        raise click.ClickException(str(e))
    lineas = [f"📦 Exportado en: {m['ruta']}",
              f"  Colecciones: " + ", ".join(f"{c['nombre']} ({c['escenas']} escenas)"
                                            for c in m["colecciones"]),
              f"  Perfiles:    " + ", ".join(f"{p['nombre']} [{p['lienzo']}]" for p in m["perfiles"]),
              f"  Multimedia:  {m['media']['archivos']} archivo(s), {_tam(m['media']['bytes'])}"]
    if m["media"]["no_encontrados"]:
        lineas.append("  ⚠ No encontrados (las fuentes quedarán vacías):")
        lineas += [f"     - {r}" for r in m["media"]["no_encontrados"]]
    lineas.append("  🔐 Claves de emisión: " + ("INCLUIDAS — no compartas este paquete"
                                                if incluir_claves else "no incluidas"))
    salida(ctx, m, "\n".join(lineas))


@cli.command()
@click.argument("paquete", type=click.Path(exists=True))
@click.option("--activar", is_flag=True, help="Dejar activos el perfil y la colección importados")
@click.option("--media", "media_dir", help="Dónde copiar imágenes/vídeos (def.: ~/OBS-media/<paquete>)")
@click.option("--sobrescribir", is_flag=True,
              help="Reemplazar perfiles/colecciones con el mismo nombre (guarda copia)")
@click.option("--config", help="Carpeta de configuración de OBS (autodetectada)")
@click.option("--forzar", is_flag=True, help="Importar aunque OBS esté abierto")
@click.option("--sistema", type=click.Choice(["linux", "windows", "macos"]), hidden=True,
              help="Simular otro sistema destino (pruebas)")
@click.pass_context
def importar(ctx, paquete, activar, media_dir, sobrescribir, config, forzar, sistema):
    """Importa un paquete creado con 'exportar' (carpeta o .zip). Cierra OBS antes."""
    try:
        r = portable.importar(paquete, config, media_dir, activar, forzar, sistema, sobrescribir)
    except RuntimeError as e:
        raise click.ClickException(str(e))
    lineas = [f"📥 Importado en {r['config']}  ({r['origen']} → {r['destino']})",
              "  Colecciones: " + (", ".join(c["nombre"] for c in r["colecciones"]) or "—"),
              "  Perfiles:    " + (", ".join(p["nombre"] for p in r["perfiles"]) or "—"),
              f"  Multimedia:  {r['media']}"]
    if r["avisos"]:
        lineas.append("  Revisa al abrir OBS:")
        lineas += [f"   • {a}" for a in r["avisos"]]
    lineas.append("  ✔ Activados: abre OBS." if r["activado"] else
                  "  Abre OBS y elígelos en los menús Perfil y Colección de escenas.")
    salida(ctx, r, "\n".join(lineas))


def main():
    try:
        cli(standalone_mode=True)
    except Exception as e:  # noqa: BLE001
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
