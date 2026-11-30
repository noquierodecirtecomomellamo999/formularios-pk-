"""Página 3: subir y leer los escaneos."""

import random

import numpy as np
import streamlit as st

import comun
from encuestas_omr import simulador
from encuestas_omr.formulario_pdf import generar_pdf
from encuestas_omr.proceso import procesar_lote
from encuestas_omr.resultados import consolidar


def _procesar(alm, eid, lote):
    aviso = st.info("Leyendo las hojas… **no cambies de página hasta que termine.** (Si se interrumpe, el lote "
                    "queda guardado y se puede leer después con «Leer ahora».)", icon="⏳")
    barra = st.progress(0.0, text="Leyendo…")

    def progreso(i, n, desc):
        barra.progress(min(1.0, i / max(n, 1)), text=f"Leyendo página {i} de {n} · {desc}")

    antes = {c.id for c in consolidar(alm, eid).cuestionarios if all(r.lote != lote for r in c.paginas.values())}
    resultados = procesar_lote(alm, eid, lote, progreso)
    barra.empty()
    aviso.empty()
    cons = consolidar(alm, eid)
    del_lote = [c for c in cons.cuestionarios if any(r.lote == lote for r in c.paginas.values())]
    st.session_state["leer_resumen"] = {
        "lote": lote,
        "paginas": len(resultados),
        "errores": sum(1 for r in resultados if r.error),
        "en_blanco": sum(1 for r in resultados if r.en_blanco),
        "nuevos": sum(1 for c in del_lote if c.id not in antes),
        "completados": sum(1 for c in del_lote if c.id in antes),
        "repetidas": sum(1 for a in cons.avisos if a.tipo == "repetida" and a.paginas[-1].lote == lote),
    }


def _resumen_lectura(resumen):
    r = resumen
    partes = [f"**{r['nuevos']} {'cuestionario nuevo' if r['nuevos'] == 1 else 'cuestionarios nuevos'}**"]
    def n(k, singular, plural):
        return f"{r[k]} {singular if r[k] == 1 else plural}"

    if r["completados"]:
        partes.append(n("completados", "cuestionario con páginas que le faltaban",
                        "cuestionarios con páginas que les faltaban"))
    if r["en_blanco"]:
        partes.append(n("en_blanco", "página en blanco", "páginas en blanco")
                      + " (dorsos del escaneo a doble cara, no cuentan)")
    if r["repetidas"]:
        partes.append(n("repetidas", "hoja que ya estaba escaneada", "hojas que ya estaban escaneadas")
                      + " (se cuenta una sola vez)")
    if r["errores"]:
        partes.append(f"**{n('errores', 'página sin leer', 'páginas sin leer')}** (abajo verás por qué)")
    texto = f"Lote {r['lote']}: {r['paginas']} páginas → " + " · ".join(partes) + "."
    if r["errores"] or (r["nuevos"] == 0 and r["completados"] == 0):
        st.warning(texto)
    else:
        st.success(texto)
    if r["nuevos"] == 0 and r["completados"] == 0 and r["paginas"] > r["errores"] + r["en_blanco"]:
        st.info("No se ha añadido ningún cuestionario: todas las hojas leídas ya estaban escaneadas antes. "
                "En «Revisar dudas → Avisos» puedes ver cuáles son y, si en realidad son hojas distintas, "
                "contarlas aparte.")


def _crear_prueba(alm, eid, n):
    """Cuestionarios rellenados al azar y 'escaneados', para probar el programa sin imprimir."""
    import tempfile
    from pathlib import Path

    m = alm.maqueta_actual(eid)
    inicio = 90001 + 1000 * len(alm.lotes(eid))  # números altos para no chocar con los reales
    with tempfile.TemporaryDirectory() as tmp:
        pdf = generar_pdf(m, Path(tmp) / "f.pdf", alm.recursos(eid), hojas=list(range(inicio, inicio + n)))
        paginas = simulador.rasterizar_pdf(pdf, 150)
        rng_py, rng = random.Random(), np.random.default_rng()
        escaneadas = []
        P = len(m.paginas)
        textos = [f"{z['pregunta']}:{z.get('opcion')}" for pg in m.paginas for z in pg.zonas if z["tipo"] == "texto_libre"]
        for k in range(n):
            resp = simulador.respuestas_aleatorias(m, rng_py)
            estilo = simulador.ESTILOS[rng_py.choice(["boligrafo", "boligrafo_fino", "lapiz", "tick", "circulo"])]
            hojas = simulador.rellenar(paginas[k * P:(k + 1) * P], m, resp, 150, estilo, rng,
                                       textos=set(textos) if rng_py.random() < 0.3 else set())
            escaneadas += [simulador.escanear(h, rng, angulo=rng_py.uniform(-1.5, 1.5)) for h in hojas]
        ruta = simulador.guardar_pdf(escaneadas, Path(tmp) / "prueba_simulada.pdf", 150)
        return alm.crear_lote(eid, [(ruta.name, ruta.read_bytes())])


def pagina():
    st.title("📥 Leer escaneos")
    activa = comun.encuesta_activa()
    if not activa:
        return
    alm, eid, enc = activa
    st.caption(f"{enc.titulo} · {enc.subtitulo}" if enc.subtitulo else enc.titulo)
    st.markdown(
        "Escanea las hojas rellenadas en un **PDF de varias páginas** (200 o 300 ppp, gris o blanco y negro) y "
        "súbelo aquí. También valen fotos o imágenes escaneadas (JPG, PNG, TIFF). Puedes subir varios archivos."
    )
    n_sub = st.session_state.get("leer_n", 0)
    archivos = st.file_uploader("Archivos escaneados", type=["pdf", "jpg", "jpeg", "png", "tif", "tiff"],
                                accept_multiple_files=True, key=f"leer_up_{n_sub}")
    if archivos and st.button(f"Leer {len(archivos)} archivo(s)", type="primary"):
        nuevos, ya_subidos = [], []
        for a in archivos:
            lote_previo = alm.lote_con_archivo(eid, a.getvalue())
            if lote_previo:
                ya_subidos.append(f"«{a.name}» ya se subió en el lote {lote_previo}: no se vuelve a leer.")
            else:
                nuevos.append((a.name, a.getvalue()))
        st.session_state["leer_ya_subidos"] = ya_subidos
        if nuevos:
            lote = alm.crear_lote(eid, nuevos)
            _procesar(alm, eid, lote)
        st.session_state["leer_n"] = n_sub + 1
        st.rerun()

    for texto in st.session_state.pop("leer_ya_subidos", []):
        st.warning(texto)
    resumen = st.session_state.pop("leer_resumen", None)
    if resumen:
        _resumen_lectura(resumen)
        st.page_link(comun.PAGINAS["revisar"], label="Ir a revisar las dudas", icon="🔍")

    with st.expander("🧪 Probar sin imprimir (datos inventados)"):
        st.caption("Crea cuestionarios rellenados al azar y 'escaneados' por ordenador para ver cómo funciona todo "
                   "el proceso. Después borra ese lote para que no cuente en los resultados.")
        n = st.number_input("Cuestionarios de prueba", 3, 40, 10)
        if st.button("Crear y leer escaneo de prueba"):
            with st.spinner("Creando hojas de prueba…"):
                lote = _crear_prueba(alm, eid, int(n))
            _procesar(alm, eid, lote)
            st.rerun()

    lotes = alm.lotes(eid)
    if not lotes:
        return
    st.subheader("Escaneos subidos")
    for meta in reversed(lotes):
        lote = meta["id"]
        prueba = any("prueba_simulada" in a for a in meta["archivos"])
        titulo = (f"Lote {lote} · {meta['fecha'].replace('T', ' ')} · {meta['paginas']} páginas"
                  + (f" · {meta['en_blanco']} en blanco" if meta.get("en_blanco") else "")
                  + (f" · ⚠️ {meta['errores']} sin leer" if meta["errores"] else "")
                  + (" · 🧪 PRUEBA" if prueba else ""))
        with st.expander(titulo):
            st.caption("Archivos: " + ", ".join(meta["archivos"]))
            if not meta.get("procesado"):
                if st.button("Leer ahora", key=f"proc_{lote}"):
                    _procesar(alm, eid, lote)
                    st.rerun()
            lectura = alm.lectura(eid, lote)
            fallos = [r for r in lectura if r.error]
            blancas = [r for r in lectura if r.en_blanco]
            avisos = [r for r in lectura if r.aviso and not r.error and not r.en_blanco]
            if fallos:
                st.markdown(f"**Páginas sin leer ({len(fallos)})**")
            for k, r in enumerate(fallos):
                c1, c2 = st.columns([2, 3])
                comun.pagina_escaneada(alm.ruta_lote(eid, lote) / r.imagen, r.origen, f"{eid}:{lote}:f{k}",
                                       contenedor=c1)
                c2.error(f"**{r.origen}**  \n{r.error}")
            if blancas and st.toggle(f"Ver las {len(blancas)} páginas en blanco (no cuentan)", key=f"bl_{lote}"):
                cols = st.columns(6)
                for k, r in enumerate(blancas):
                    datos = comun.miniatura(alm.ruta_lote(eid, lote) / r.imagen, 100)
                    if datos:
                        cols[k % 6].image(datos, caption=r.origen.split(", ")[-1], width="stretch")
            for r in avisos:
                st.caption(f"ℹ️ {r.origen}: {r.aviso}")
            if meta.get("procesado") and st.button(
                    "🔄 Volver a leer este lote", key=f"releer_{lote}",
                    help="Lee otra vez las hojas de este lote con la versión actual del programa (por ejemplo, "
                         "para que reconozca las páginas en blanco de los lotes subidos antes). Las respuestas "
                         "ya revisadas a mano se conservan."):
                _procesar(alm, eid, lote)
                st.rerun()
            confirmar = st.checkbox("Quiero borrar este lote", key=f"conf_{lote}")
            if st.button("🗑️ Borrar lote", key=f"borrar_{lote}", disabled=not confirmar):
                alm.borrar_lote(eid, lote)
                st.rerun()
