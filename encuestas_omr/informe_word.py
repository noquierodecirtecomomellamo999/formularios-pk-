"""Informe de resultados en Word (.docx), con el mismo contenido que el PDF, para poder retocarlo."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from PIL import Image as PILImage

from . import graficos
from .almacen import Almacen
from .analisis import aviso_pocas, aviso_pocas_global, texto_base
from .grupos import Filtro
from .informe_datos import TablaTexto, preparar, puntos_como_leer, tablas_pregunta
from .recortes import guardar_png, recorte_texto

AZUL = RGBColor(0x1C, 0x5C, 0xAB)
GRIS = RGBColor(0x52, 0x51, 0x4E)
AMBAR = RGBColor(0x8A, 0x5A, 0x00)
FONDO_CABECERA = "F0EFEC"
FONDO_SUAVE = "F7F6F3"
ANCHO_UTIL_MM = 174


# --------------------------------------------------------------------------- utilidades
def _texto_rico(parrafo, texto: str, tam: float | None = None, color: RGBColor | None = None,
                negrita: bool = False, cursiva: bool = False) -> None:
    """Añade texto con partes en <b>negrita</b>."""
    for k, trozo in enumerate(re.split(r"</?b>", texto)):
        if not trozo:
            continue
        run = parrafo.add_run(trozo)
        run.bold = negrita or k % 2 == 1
        run.italic = cursiva
        if tam:
            run.font.size = Pt(tam)
        if color is not None:
            run.font.color.rgb = color


def _parrafo(doc, texto: str = "", tam: float | None = None, color=None, negrita=False, cursiva=False,
             antes: float = 0, despues: float = 4, estilo: str | None = None):
    p = doc.add_paragraph(style=estilo) if estilo else doc.add_paragraph()
    p.paragraph_format.space_before = Pt(antes)
    p.paragraph_format.space_after = Pt(despues)
    if texto:
        _texto_rico(p, texto, tam, color, negrita, cursiva)
    return p


def _sombrear(celda, color_hex: str) -> None:
    tcPr = celda._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), color_hex)
    tcPr.append(shd)


def _bordes_suaves(tabla) -> None:
    """Solo líneas horizontales finas, como en el PDF."""
    tblPr = tabla._tbl.tblPr
    bordes = OxmlElement("w:tblBorders")
    for lado in ("top", "left", "bottom", "right", "insideH", "insideV"):
        b = OxmlElement(f"w:{lado}")
        if lado in ("left", "right", "insideV"):
            b.set(qn("w:val"), "nil")
        else:
            b.set(qn("w:val"), "single")
            b.set(qn("w:sz"), "4")
            b.set(qn("w:color"), "C3C2B7")
        bordes.append(b)
    tblPr.append(bordes)


def _celda(celda, texto: str, negrita=False, derecha=False, tam=9, color=None, cursiva=False) -> None:
    celda.text = ""
    p = celda.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    if derecha:
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _texto_rico(p, texto, tam, color, negrita, cursiva)


def _tabla(doc, t: TablaTexto, ancho_mm: float = ANCHO_UTIL_MM) -> None:
    n = len(t.cabecera)
    tabla = doc.add_table(rows=1 + len(t.filas), cols=n)
    tabla.alignment = WD_TABLE_ALIGNMENT.LEFT
    tabla.autofit = False
    _bordes_suaves(tabla)
    if t.anchos_cm:
        anchos = [Mm(a * 10) for a in t.anchos_cm]
    elif n == 1:
        anchos = [Mm(ancho_mm)]
    else:
        resto = min(20.0, (ancho_mm - 45) / (n - 1))  # columnas de números
        anchos = [Mm(ancho_mm - resto * (n - 1))] + [Mm(resto)] * (n - 1)
    for k, texto in enumerate(t.cabecera):
        c = tabla.rows[0].cells[k]
        _celda(c, texto, negrita=True, derecha=k > 0, tam=8.5)
        _sombrear(c, FONDO_CABECERA)
    for i, fila in enumerate(t.filas, start=1):
        total = i > len(t.filas) - t.totales
        for k, texto in enumerate(fila):
            _celda(tabla.rows[i].cells[k], texto, negrita=total and k == 0 and "Sin respuesta" not in texto
                   and "no cuenta" not in texto, derecha=k > 0, color=GRIS if total else None,
                   cursiva=total and ("no cuenta" in fila[0]))
    # Ancho en las celdas (Word) y en la rejilla de la tabla (LibreOffice)
    for k, columna in enumerate(tabla.columns):
        columna.width = anchos[k] if k < len(anchos) else anchos[-1]
    for fila in tabla.rows:
        for k, c in enumerate(fila.cells):
            c.width = anchos[k] if k < len(anchos) else anchos[-1]
    _parrafo(doc, despues=2)


def _imagen(doc, ruta: Path, ancho_max_mm: float = 160, alto_max_mm: float = 95) -> None:
    with PILImage.open(ruta) as im:
        w, h = im.size
    ancho = min(ancho_max_mm, w / 200 * 25.4)
    if ancho * h / w > alto_max_mm:
        ancho = alto_max_mm * w / h
    doc.add_picture(str(ruta), width=Mm(ancho))


def _campo_pagina(parrafo) -> None:
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "1"
    r.append(t)
    fld.append(r)
    parrafo._p.append(fld)


def _cabecera_y_pie(doc, enc, recursos: Path) -> None:
    sec = doc.sections[0]
    cab = enc.cabecera
    tabla = sec.header.add_table(rows=1, cols=2, width=Mm(ANCHO_UTIL_MM))
    izq, der = tabla.rows[0].cells
    izq.width, der.width = Mm(110), Mm(64)
    izq.text = ""
    for i, linea in enumerate(cab.lineas_izquierda[:4]):
        p = izq.paragraphs[0] if i == 0 else izq.add_paragraph()
        p.paragraph_format.space_after = Pt(0)
        _texto_rico(p, linea, 7.5, None if i == 0 else GRIS, negrita=i == 0)
    der.text = ""
    p = der.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    for nombre in cab.logos:
        ruta = recursos / nombre
        if ruta.exists():
            p.add_run().add_picture(str(ruta), height=Mm(13))
            p.add_run("  ")
    pie = sec.footer.paragraphs[0]
    _texto_rico(pie, (enc.pie + "    ·    ") if enc.pie else "", 8, GRIS)
    _texto_rico(pie, "Página ", 8, GRIS)
    _campo_pagina(pie)


# --------------------------------------------------------------------------- informe
def generar_informe_word(almacen: Almacen, encuesta_id: str, destino: Path, textos: dict | None = None,
                         graficos_elegidos: dict[str, str] | None = None, filtro: Filtro | None = None) -> Path:
    datos = preparar(almacen, encuesta_id, textos, filtro)
    enc, cons, t, por_id = datos.enc, datos.cons, datos.textos, datos.por_id
    elegidos = graficos_elegidos or {}
    frases = t.get("frases") or {}
    recursos = almacen.recursos(encuesta_id)
    tmp = Path(tempfile.mkdtemp(prefix="informe_word_"))

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin = sec.right_margin = Mm(18)
    sec.top_margin, sec.bottom_margin = Mm(30), Mm(20)
    sec.header_distance, sec.footer_distance = Mm(8), Mm(8)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10)
    for nombre, tam in (("Heading 1", 13), ("Heading 2", 11)):
        estilo = doc.styles[nombre]
        estilo.font.size = Pt(tam)
        estilo.font.color.rgb = AZUL if nombre == "Heading 1" else RGBColor(0, 0, 0)
        estilo.font.name = "Calibri"
    _cabecera_y_pie(doc, enc, recursos)

    p = _parrafo(doc, t["titulo"], 16, negrita=True, despues=2)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for linea in ([enc.subtitulo] if enc.subtitulo else []) + ([f"Solo el grupo: {cons.grupo}"] if cons.grupo else []):
        p = _parrafo(doc, linea, 11, GRIS, despues=2)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if t.get("introduccion"):
        _parrafo(doc, t["introduccion"], antes=8, despues=8)

    ficha = doc.add_table(rows=len(datos.ficha), cols=2)
    ficha.autofit = False
    ficha.columns[0].width, ficha.columns[1].width = Mm(90), Mm(84)
    for fila, (a, b) in zip(ficha.rows, datos.ficha):
        _celda(fila.cells[0], a, tam=9.5)
        _celda(fila.cells[1], b, negrita=True, tam=9.5)
        for c, ancho in zip(fila.cells, (90, 84)):
            c.width = Mm(ancho)
            _sombrear(c, FONDO_CABECERA)
    if aviso_pocas_global(len(cons.validos)):
        _parrafo(doc, aviso_pocas_global(len(cons.validos)), 9, AMBAR, negrita=True, antes=6)
    doc.add_heading("Cómo leer este informe", level=1)
    for punto in puntos_como_leer(enc, bool(datos.comparaciones)):
        p = doc.add_paragraph(style="List Bullet")
        _texto_rico(p, punto, 9.5)

    manuscritos = []
    for e in enc.elementos:
        if e.tipo == "seccion":
            doc.add_heading(e.etiqueta, level=1)
            continue
        if e.tipo == "texto":
            _parrafo(doc, e.etiqueta, negrita=True, antes=6)
            continue
        r = por_id[e.id]
        h = doc.add_heading(e.etiqueta, level=2)
        h.paragraph_format.keep_with_next = True
        base = texto_base(r)
        if base:
            _parrafo(doc, base, 8.5, GRIS, despues=2).paragraph_format.keep_with_next = True
        pocas = aviso_pocas(r, len(cons.validos))
        if pocas:
            _parrafo(doc, pocas, 8.5, AMBAR, negrita=True, despues=2).paragraph_format.keep_with_next = True
        if e.tipo == "abierta":
            for x in r.textos:
                _texto_rico(doc.add_paragraph(style="List Bullet"), x)
            _parrafo(doc, f"<b>Resultado:</b> {frases.get(e.id) or r.frase}", antes=2)
            if r.n_escritos > len(r.textos):
                manuscritos.append(e.id)
            continue
        img = graficos.grafico(r, tmp / f"{e.id}.png", elegidos.get(e.id))
        if img:
            _imagen(doc, img)
        for tabla in tablas_pregunta(r):
            _tabla(doc, tabla)
        _parrafo(doc, f"<b>Resultado:</b> {frases.get(e.id) or r.frase}", antes=2)
        if r.especifique:
            _parrafo(doc, "Respuestas escritas: " + "; ".join(r.especifique), 8.5, GRIS, cursiva=True)
        if r.n_especifique_sin_transcribir:
            manuscritos.append(e.id)
        if r.n_dudosas:
            _parrafo(doc, f"Incluye {r.n_dudosas} respuesta(s) dudosa(s) sin revisar.", 8.5, GRIS, cursiva=True)
        c = datos.comparaciones.get(e.id)
        if c:
            _tabla(doc, TablaTexto(["", "Ahora", datos.nombre_comparacion, "Diferencia"],
                                   [list(f) for f in c.filas], anchos_cm=[6.2, 3.2, 3.8, 2.8]))
            _parrafo(doc, c.frase, 8.5, GRIS, cursiva=True)

    if t.get("incluir_recortes", True) and manuscritos:
        recortes = []
        for item in cons.textos:
            if item.pregunta not in manuscritos or item.cuestionario in cons.descartados \
                    or item.cuestionario in cons.fuera_de_grupo:
                continue
            resp = cons.respuestas[item.cuestionario][item.pregunta]
            ya = resp.texto if item.opcion is None else resp.especifique.get(item.opcion, {}).get("texto")
            if ya:
                continue
            img = recorte_texto(almacen, encuesta_id, item.ref, item.pregunta, item.tipo_texto, item.opcion)
            if img is not None:
                recortes.append((item, guardar_png(img, tmp / f"rec_{item.cuestionario}_{item.pregunta}_{item.opcion}.png"),
                                 img.shape))
        if recortes:
            doc.add_page_break()
            doc.add_heading("Anexo: comentarios escritos a mano", level=1)
            _parrafo(doc, "Recortes de los cuestionarios escaneados con texto escrito que no se ha transcrito.",
                     8.5, GRIS, cursiva=True)
            for item, ruta, (alto, ancho) in recortes:
                e = enc.pregunta(item.pregunta)
                _parrafo(doc, f"{e.numero} {e.texto[:80]} — cuestionario {item.cuestionario}".strip(), 8.5, GRIS,
                         cursiva=True, antes=4, despues=1)
                doc.add_picture(str(ruta), width=Mm(min(160, ancho / 8)))

    evolucion = datos.evolucion()
    if evolucion:
        doc.add_page_break()
        doc.add_heading(f"Evolución respecto a «{datos.nombre_comparacion}»", level=1)
        _parrafo(doc, "Porcentajes sobre las personas que responden en cada encuesta (n = número de personas). Las "
                      "diferencias de porcentaje se dan en puntos.", 8.5, GRIS, cursiva=True)
        _tabla(doc, TablaTexto(["Pregunta", "", "Ahora", datos.nombre_comparacion, "Diferencia"],
                               [list(f) for f in evolucion], anchos_cm=[5.6, 3.4, 2.8, 3.2, 2.4]))

    if t.get("conclusiones"):
        doc.add_heading("Conclusiones", level=1)
        for linea in t["conclusiones"].splitlines():
            linea = linea.strip()
            if not linea:
                continue
            if linea.startswith(("- ", "• ", "* ")):
                _texto_rico(doc.add_paragraph(style="List Bullet"), linea[2:])
            else:
                _parrafo(doc, linea)
    if t.get("cierre"):
        _parrafo(doc, "", despues=12)
        for linea in t["cierre"].splitlines():
            _parrafo(doc, linea, despues=0)

    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    doc.core_properties.title = t["titulo"]
    doc.core_properties.author = enc.cabecera.lineas_izquierda[0] if enc.cabecera.lineas_izquierda else ""
    doc.save(str(destino))
    return destino
