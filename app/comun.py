"""Utilidades compartidas por las páginas de la aplicación."""

from __future__ import annotations

import hashlib
import io
import os
import sys
import threading
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import streamlit as st  # noqa: E402

from encuestas_omr.almacen import Almacen  # noqa: E402
from encuestas_omr.modelo import Encuesta  # noqa: E402


@st.cache_resource
def almacen() -> Almacen:
    a = Almacen()
    a.instalar_ejemplos()
    return a


def nombre_encuesta(d: dict) -> str:
    return f"{d['titulo']} · {d['subtitulo']}" if d.get("subtitulo") else d["titulo"]


def seleccionar(id_: str | None) -> None:
    """Cambia la encuesta activa en la próxima ejecución (usar antes de st.rerun).

    No se toca directamente el selector lateral porque ya está dibujado en esta ejecución.
    """
    st.session_state["_encuesta_pendiente"] = id_ or ""


def selector_encuesta() -> str | None:
    alm = almacen()
    lista = alm.listar()
    if not lista:
        return None
    ids = [x["id"] for x in lista]
    nombres = {x["id"]: nombre_encuesta(x) for x in lista}
    if "_encuesta_pendiente" in st.session_state:
        pendiente = st.session_state.pop("_encuesta_pendiente")
        st.session_state["encuesta_id"] = pendiente
        st.session_state["sel_encuesta"] = pendiente if pendiente in ids else ids[0]
    if st.session_state.get("sel_encuesta") not in ids:
        st.session_state["sel_encuesta"] = st.session_state.get("encuesta_id") if \
            st.session_state.get("encuesta_id") in ids else ids[0]
    elegido = st.sidebar.selectbox("Encuesta de trabajo", ids, format_func=lambda i: nombres[i], key="sel_encuesta")
    st.session_state["encuesta_id"] = elegido
    return elegido


def encuesta_activa() -> tuple[Almacen, str, Encuesta] | None:
    alm = almacen()
    eid = st.session_state.get("encuesta_id")
    if not eid or not alm.existe(eid):
        st.info("Primero crea o elige una encuesta en el menú de la izquierda.")
        return None
    otros = alm.marcar_en_uso(eid)
    if otros:
        st.warning(f"Esta encuesta se está usando ahora también en otro ordenador ({', '.join(otros)}). Si las "
                   "dos cambiáis cosas a la vez, se puede perder trabajo: mejor turnarse.", icon="👥")
    return alm, eid, alm.cargar(eid)


def iniciar(clave: str, valor) -> str:
    """Da valor inicial a un widget solo la primera vez (patrón recomendado por Streamlit)."""
    if clave not in st.session_state:
        st.session_state[clave] = valor
    return clave


def lineas(texto: str) -> list[str]:
    return [l.strip() for l in (texto or "").splitlines() if l.strip()]


def png(imagen) -> bytes:
    """numpy (gris o RGB) -> bytes PNG para st.image / descargas."""
    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(imagen).save(buf, format="PNG")
    return buf.getvalue()


def vista_previa_pdf(ruta: Path, dpi: int = 70) -> list[bytes]:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(ruta))
    try:
        res = []
        for i in range(len(pdf)):
            img = pdf[i].render(scale=dpi / 72).to_pil()
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            res.append(buf.getvalue())
        return res
    finally:
        pdf.close()


def cache_png(clave: str, generar) -> bytes | None:
    """Guarda en la sesión imágenes ya generadas (gráficos), para no rehacerlas en cada clic."""
    cache = st.session_state.setdefault("_cache_png", {})
    h = hashlib.md5(clave.encode("utf-8")).hexdigest()
    if h not in cache:
        if len(cache) > 300:
            cache.clear()
        cache[h] = generar()
    return cache[h]


def miniatura(ruta: Path, ancho: int) -> bytes | None:
    """Imagen reducida de una página escaneada (JPEG), guardada en la sesión."""
    ruta = Path(ruta)
    if not ruta.exists():
        return None

    def generar():
        from PIL import Image

        with Image.open(ruta) as im:
            im = im.convert("L")
            im.thumbnail((ancho * 2, ancho * 3))  # el doble, para que se vea nítida en pantallas de alta densidad
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=85)
            return buf.getvalue()

    return cache_png(f"mini:{ruta}:{ruta.stat().st_mtime}:{ancho}", generar)


@st.dialog("Página escaneada", width="large")
def _dialogo_pagina(ruta: str, titulo: str):
    st.caption(titulo)
    st.image(Path(ruta).read_bytes(), width="stretch")


def pagina_escaneada(ruta: Path, titulo: str, clave: str, ancho: int = 240, contenedor=None) -> None:
    """Miniatura de una página escaneada con un botón para verla entera."""
    c = contenedor or st
    datos = miniatura(ruta, ancho)
    if datos is None:
        c.caption("(no hay imagen de esta página)")
        return
    c.image(datos, width=ancho, caption=titulo)
    if c.button("🔍 Ver entera", key=f"ver:{clave}"):
        _dialogo_pagina(str(ruta), titulo)


# --------------------------------------------------------------------------- tareas de fondo
_estado_fondo: dict = {}  # resultados de las tareas de fondo (una vez por cada arranque del programa)


def tareas_de_fondo() -> None:
    """Al arrancar: copia de seguridad si toca y consulta de versiones nuevas, sin hacer esperar."""
    if _estado_fondo.get("lanzadas"):
        return
    _estado_fondo["lanzadas"] = True
    from encuestas_omr import mantenimiento

    raiz = almacen().raiz

    def copia():
        try:
            if mantenimiento.copia_necesaria(raiz):
                _estado_fondo["copia"] = mantenimiento.hacer_copia(raiz)
        except Exception as e:  # sin espacio en disco, permisos…: se avisa, pero no se para el programa
            _estado_fondo["error_copia"] = str(e)

    def version():
        _estado_fondo["version"] = mantenimiento.version_publicada()

    threading.Thread(target=copia, daemon=True).start()
    if not os.environ.get("ENCUESTAS_OMR_SIN_INTERNET"):
        threading.Thread(target=version, daemon=True).start()


def version_nueva() -> str | None:
    from encuestas_omr import mantenimiento

    v = _estado_fondo.get("version")
    return v if v and mantenimiento.es_mas_nueva(v) else None


def panel_copias() -> None:
    from encuestas_omr import mantenimiento

    raiz = almacen().raiz
    with st.popover("💾 Copias de seguridad", width="stretch"):
        hechas = mantenimiento.copias(raiz)
        if hechas:
            fecha = datetime.fromtimestamp(hechas[-1].stat().st_mtime)
            st.caption(f"Última copia: **{fecha:%d/%m/%Y %H:%M}** ({len(hechas)} guardadas).")
        else:
            st.caption("Todavía no hay ninguna copia.")
        st.caption(f"El programa hace una copia sola cada {mantenimiento.DIAS_ENTRE_COPIAS} días si ha habido "
                   f"cambios, y guarda las {mantenimiento.COPIAS_A_CONSERVAR} últimas en la carpeta "
                   f"«{mantenimiento.CARPETA_COPIAS}». Para protegerte de una avería del ordenador, copia de vez "
                   "en cuando esa carpeta a un USB o a la nube.")
        if _estado_fondo.get("error_copia"):
            st.warning(f"La última copia automática no se ha podido hacer: {_estado_fondo['error_copia']}")
        if st.button("Hacer una copia ahora", width="stretch"):
            with st.spinner("Haciendo la copia…"):
                ruta = mantenimiento.hacer_copia(raiz)
            st.success(f"Copia guardada: {ruta.name}")
        if os.name == "nt" and (raiz / mantenimiento.CARPETA_COPIAS).exists():
            st.button("📂 Abrir la carpeta de copias", width="stretch",
                      on_click=lambda: os.startfile(raiz / mantenimiento.CARPETA_COPIAS))


def panel_carpeta_datos() -> None:
    """Elegir la carpeta de datos (por ejemplo, una carpeta compartida en OneDrive para trabajar entre dos)."""
    from encuestas_omr import almacen as mod

    actual = almacen().raiz
    mensaje = st.session_state.pop("_aviso_carpeta", None)
    if mensaje:
        st.success(mensaje)
    with st.popover("📁 Cambiar la carpeta de datos", width="stretch"):
        if os.environ.get("ENCUESTAS_OMR_DATOS"):
            st.caption("La carpeta de datos está fijada con la variable de entorno ENCUESTAS_OMR_DATOS.")
            return
        st.markdown("**Trabajar entre dos ordenadores**")
        st.caption("Elegid en los dos ordenadores la misma carpeta compartida (OneDrive, Google Drive o una carpeta "
                   "de red). Así las dos veis las mismas encuestas, y cualquiera puede imprimir, leer las hojas o "
                   "hacer el informe.")
        for k, (nombre, ruta) in enumerate(mod.sugerencias_carpeta()):
            st.button(f"Usar {nombre}", key=f"cd_sug_{k}", width="stretch",
                      on_click=lambda r=ruta: st.session_state.update(cd_ruta=str(r)))
        ruta = st.text_input("Carpeta", key="cd_ruta", placeholder="C:\\Users\\…\\OneDrive\\Encuestas CIRENC",
                             help="Copia la ruta desde la barra de direcciones del Explorador de archivos.")
        copiar = st.checkbox("Si la carpeta está vacía, copiar allí mis encuestas actuales", value=True,
                             key="cd_copiar")
        if st.button("Usar esta carpeta", type="primary", width="stretch", disabled=not (ruta or "").strip()):
            try:
                texto = mod.cambiar_carpeta_datos(Path(ruta.strip().strip('"')), actual, copiar)
            except OSError as e:
                st.error(f"No se puede usar esa carpeta: {e}")
            else:
                almacen.clear()
                st.session_state["_aviso_carpeta"] = texto
                st.rerun()
        st.caption("⚠️ No trabajéis a la vez en la misma encuesta: si el programa ve que otro ordenador la está "
                   "usando, avisa.")
        if mod.leer_config().get("carpeta_datos"):
            if st.button("Volver a la carpeta de siempre (Documentos)", width="stretch"):
                mod.guardar_config({"carpeta_datos": None})
                almacen.clear()
                st.session_state["_aviso_carpeta"] = "Se vuelve a usar la carpeta de siempre."
                st.rerun()
