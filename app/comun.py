"""Utilidades compartidas por las páginas de la aplicación."""

from __future__ import annotations

import hashlib
import io
import sys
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
