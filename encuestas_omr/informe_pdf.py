"""Informe de resultados en PDF (ReportLab), con la estructura habitual de los informes de satisfacción:

ficha técnica → por cada pregunta: gráfico, tabla y frase de resultado → comentarios
escritos → conclusiones.
"""

from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas as canvas_mod
from reportlab.platypus import (Image, KeepTogether, ListFlowable, ListItem, PageBreak, Paragraph,
                                SimpleDocTemplate, Spacer, Table, TableStyle)
from xml.sax.saxutils import escape

from PIL import Image as PILImage

from . import fuentes, graficos
from .almacen import Almacen
from .analisis import (POCAS_RESPUESTAS, ResumenPregunta, aviso_pocas, conclusiones_automaticas, num, pct, resumir,
                       texto_base)
from .fuentes import CURSIVA, NEGRITA, NORMAL
from .recortes import guardar_png, recorte_texto
from .resultados import Consolidado, consolidar

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
AZUL = colors.HexColor("#1c5cab")
GRIS_TABLA = colors.HexColor("#f0efec")
LINEA = colors.HexColor("#c3c2b7")
TINTA_2 = colors.HexColor("#52514e")
AMBAR = colors.HexColor("#8a5a00")  # avisos (texto oscuro, legible al imprimir)
ANCHO_UTIL = 174 * mm


def _estilos():
    fuentes.registrar()
    base = ParagraphStyle("base", fontName=NORMAL, fontSize=10, leading=13.5)
    return {
        "base": base,
        "titulo": ParagraphStyle("titulo", base, fontName=NEGRITA, fontSize=15, leading=19, alignment=TA_CENTER,
                                 spaceAfter=2 * mm),
        "subtitulo": ParagraphStyle("subtitulo", base, fontSize=11, alignment=TA_CENTER, textColor=TINTA_2,
                                    spaceAfter=5 * mm),
        "seccion": ParagraphStyle("seccion", base, fontName=NEGRITA, fontSize=12.5, leading=16, textColor=AZUL,
                                  spaceBefore=5 * mm, spaceAfter=2 * mm),
        "pregunta": ParagraphStyle("pregunta", base, fontName=NEGRITA, fontSize=10.5, leading=14, spaceBefore=4 * mm,
                                   spaceAfter=1.5 * mm),
        "resultado": ParagraphStyle("resultado", base, spaceBefore=1.5 * mm),
        "nota": ParagraphStyle("nota", base, fontName=CURSIVA, fontSize=8.5, leading=11, textColor=TINTA_2),
        "base_dato": ParagraphStyle("base_dato", base, fontSize=8.5, leading=11, textColor=TINTA_2, spaceAfter=1.5 * mm),
        "aviso": ParagraphStyle("aviso", base, fontName=NEGRITA, fontSize=8.5, leading=11, textColor=AMBAR,
                                spaceAfter=1.5 * mm),
        "leer": ParagraphStyle("leer", base, fontSize=8.8, leading=11.8, leftIndent=10, firstLineIndent=-8,
                               spaceAfter=0.8 * mm),
        "celda": ParagraphStyle("celda", base, fontSize=9, leading=11.5),
        "celda_n": ParagraphStyle("celda_n", base, fontName=NEGRITA, fontSize=9, leading=11.5),
    }


def _p(texto: str, estilo) -> Paragraph:
    return Paragraph(escape(texto).replace("\n", "<br/>"), estilo)


def fecha_larga(d: date) -> str:
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


def textos_por_defecto(enc, cons: Consolidado, resumenes: list[ResumenPregunta]) -> dict:
    hoy = date.today()
    n = len(cons.validos)
    programa = f" ({enc.subtitulo})" if enc.subtitulo else ""
    return {
        "titulo": f"{enc.titulo} — Resultados",
        "introduccion": (f"Encuesta realizada en {MESES[hoy.month - 1]} de {hoy.year} a {n} "
                         f"{'persona' if n == 1 else 'personas'}{programa}. {enc.introduccion}").strip(),
        "conclusiones": conclusiones_automaticas(resumenes),
        "cierre": "",
        "incluir_recortes": True,
    }


class _CanvasNumerado(canvas_mod.Canvas):
    """Canvas que conoce el número total de páginas (para el pie "Página X de Y")."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._paginas = []

    def showPage(self):
        self._paginas.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._paginas)
        for estado in self._paginas:
            self.__dict__.update(estado)
            self.setFont(NORMAL, 8)
            self.setFillColor(TINTA_2)
            self.drawRightString(192 * mm, 10 * mm, f"Página {self._pageNumber} de {total}")
            super().showPage()
        super().save()


def _tabla(filas: list[list], anchos: list[float], cabecera: bool = True, totales: int = 0) -> Table:
    """``totales``: número de filas finales de resumen (total, sin respuesta), separadas con una línea."""
    t = Table(filas, colWidths=anchos, hAlign="LEFT", repeatRows=1 if cabecera else 0)
    estilo = [
        ("FONTNAME", (0, 0), (-1, -1), NORMAL),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINEA),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
    ]
    if cabecera:
        estilo += [("FONTNAME", (0, 0), (-1, 0), NEGRITA), ("BACKGROUND", (0, 0), (-1, 0), GRIS_TABLA),
                   ("LINEBELOW", (0, 0), (-1, 0), 0.8, TINTA_2)]
    if totales:
        estilo += [("LINEABOVE", (0, -totales), (-1, -totales), 0.8, TINTA_2),
                   ("TEXTCOLOR", (0, -totales), (-1, -1), TINTA_2)]
    t.setStyle(TableStyle(estilo))
    return t


def _cabecera(textos: list[str], est, alineaciones: list[int] | None = None) -> list[Paragraph]:
    """Celdas de cabecera que pueden partirse en dos líneas (sin montarse unas sobre otras)."""
    res = []
    for k, t in enumerate(textos):
        estilo = ParagraphStyle(f"cab{k}", est["celda_n"], fontSize=8.5, leading=10,
                                alignment=(alineaciones[k] if alineaciones else (0 if k == 0 else 2)))
        res.append(Paragraph(escape(t), estilo))
    return res


def _tabla_pregunta(r: ResumenPregunta, est, colores: list[str] | None = None, ancho: float = 164 * mm) -> list:
    """Tablas de una pregunta: cada respuesta con su número de personas y porcentaje, y debajo el total
    sobre el que se calculan los porcentajes y las respuestas en blanco (que no cuentan).

    ``colores``: color de cada opción en el quesito de al lado (la tabla hace de leyenda)."""
    e = r.elemento
    celda, celda_n = est["celda"], est["celda_n"]
    gris = ParagraphStyle("gris", celda, fontName=CURSIVA, textColor=TINTA_2)
    if e.tipo in ("unica", "multiple"):
        maximo = max((f.n for f in r.tabla), default=0)
        muestra = [""] if colores else []
        filas = [muestra + _cabecera(["Respuesta", "Personas", "% de quienes responden"], est)]
        for f in r.tabla:
            estilo = celda_n if f.n == maximo and maximo > 0 else celda
            filas.append(muestra + [Paragraph(escape(f.etiqueta), estilo), str(f.n), pct(f.pct)])
        totales = 1
        if e.tipo == "unica":
            filas.append(muestra + [Paragraph("Total que responde", celda_n), str(r.n_validas),
                                    "100 %" if r.n_validas else ""])
        else:
            filas.append(muestra + [Paragraph("Personas que responden (pueden marcar varias)", celda_n),
                                    str(r.n_validas), ""])
        if r.n_blanco:
            filas.append(muestra + [Paragraph("Sin respuesta (no cuenta en los %)", gris), str(r.n_blanco), ""])
            totales += 1
        anchos = [ancho - 52 * mm, 22 * mm, 30 * mm]
        if colores:
            anchos = [4 * mm, anchos[0] - 4 * mm] + anchos[1:]
        t = _tabla(filas, anchos, totales=totales)
        if colores:
            estilo = [("LEFTPADDING", (0, 0), (0, -1), 0), ("RIGHTPADDING", (0, 0), (0, -1), 0)]
            for k, c in enumerate(colores[:len(r.tabla)]):
                if r.tabla[k].n:
                    estilo += [("BACKGROUND", (0, k + 1), (0, k + 1), colors.HexColor(c)),
                               ("LINEBELOW", (0, k + 1), (0, k + 1), 1.5, colors.white)]
            t.setStyle(TableStyle(estilo))
        return [t]
    if e.tipo == "escala":
        u = r.umbral
        multi = len(r.filas) > 1
        extras = " / ".join(e.extras)
        cab = (["Aspecto"] if multi else []) + ["Media", "Mediana", f"% que puntúa {num(u)} o más", "Puntúan"]
        if e.extras:
            cab.append(extras)
        cab.append("En blanco")
        filas = [_cabecera(cab, est) if multi else _cabecera(cab, est, [2] * len(cab))]
        for f in r.filas:
            fila = ([Paragraph(escape(f.etiqueta), celda)] if multi else []) + [
                num(f.media), num(f.mediana), pct(f.pct_umbral), str(f.n)]
            if e.extras:
                fila.append(str(f.n_extras))
            fila.append(str(f.n_blanco))
            filas.append(fila)
        anchos = [16 * mm, 20 * mm, 26 * mm, 19 * mm] + ([20 * mm] if e.extras else []) + [19 * mm]
        if multi:
            anchos = [ANCHO_UTIL - sum(anchos)] + anchos
        piezas = [_tabla(filas, anchos)]
        etiquetas = list(e.valores) + list(e.extras)
        if multi:
            # Reparto completo: cuántas personas dan cada puntuación en cada aspecto
            cab = _cabecera(["Personas que dan cada puntuación"] + etiquetas, est, [0] + [1] * len(etiquetas))
            filas = [cab] + [[Paragraph(escape(f.etiqueta), celda)] + [str(d.n) if d.n else "·" for d in f.distribucion]
                             for f in r.filas]
            nval = len(e.valores)
            col_valor = min(12 * mm, (ANCHO_UTIL - 58 * mm - 16 * mm * len(e.extras)) / nval)
            anchos = [col_valor] * nval + [16 * mm] * len(e.extras)
            t = _tabla(filas, [ANCHO_UTIL - sum(anchos)] + anchos)
            t.setStyle(TableStyle([("ALIGN", (1, 0), (-1, -1), "CENTER")]))
            piezas += [Spacer(1, 2 * mm), t]
        else:
            f = r.filas[0]
            nval = len(e.valores)
            dist = [_cabecera(["Puntuación", "Personas", "% de quienes puntúan"], est)]
            for k, d in enumerate(f.distribucion):
                if k < nval:
                    dist.append([d.etiqueta, str(d.n), pct(100 * d.n / f.n) if f.n else "–"])
            dist.append([Paragraph("Total que puntúa", celda_n), str(f.n), "100 %" if f.n else ""])
            totales = 1
            for k, d in enumerate(f.distribucion[nval:]):
                dist.append([Paragraph(f"{escape(d.etiqueta)} (no cuenta en la media)", gris), str(d.n), ""])
                totales += 1
            if f.n_blanco:
                dist.append([Paragraph("Sin respuesta (no cuenta en la media)", gris), str(f.n_blanco), ""])
                totales += 1
            piezas += [Spacer(1, 2 * mm), _tabla(dist, [62 * mm, 24 * mm, 32 * mm], totales=totales)]
        return piezas
    if e.tipo == "numero" and r.numeros:
        import statistics

        filas = [["Responden", "Media", "Mediana", "Mínimo", "Máximo"],
                 [str(len(r.numeros)), num(statistics.fmean(r.numeros), 1), num(statistics.median(r.numeros), 1),
                  str(min(r.numeros)), str(max(r.numeros))]]
        return [_tabla(filas, [28 * mm] * 5)]
    return []


def _como_leer(enc, est) -> list:
    """Explicación de cómo se calculan los datos del informe."""
    tipos = {e.tipo for e in enc.preguntas}
    puntos = [
        "<b>Personas</b>: cuántas personas eligen cada respuesta.",
        "<b>Porcentajes</b>: se calculan sobre las personas que <b>responden</b> a cada pregunta, no sobre el "
        "total de cuestionarios. Quien deja una pregunta en blanco aparece aparte, como «Sin respuesta», y no "
        "cuenta en los porcentajes. Debajo de cada pregunta se indica cuántas personas responden.",
    ]
    if "multiple" in tipos:
        puntos.append("En las preguntas en las que se pueden marcar <b>varias opciones</b>, cada porcentaje es "
                      "la parte de las personas que marca esa opción, así que la suma pasa de 100.")
    if "escala" in tipos:
        puntos.append("<b>Puntuaciones</b>: la <b>media</b> es el promedio de las puntuaciones; la <b>mediana</b> "
                      "es la del medio (la mitad de las personas puntúa eso o más); también se da el porcentaje "
                      "que puntúa alto y cuántas personas dan cada puntuación. Las respuestas como «No usa» no "
                      "cuentan en la media.")
    puntos.append(f"Con <b>menos de {POCAS_RESPUESTAS} respuestas</b> cada persona pesa mucho en los porcentajes "
                  "(con 3 personas, cada una es un 33 %): se avisa en la pregunta y conviene leer esos datos "
                  "con cautela.")
    return [_p("Cómo leer este informe", est["seccion"])] + [
        Paragraph("•&nbsp;&nbsp;" + t, est["leer"]) for t in puntos]


def generar_informe(almacen: Almacen, encuesta_id: str, destino: Path, textos: dict | None = None,
                    graficos_elegidos: dict[str, str] | None = None) -> Path:
    fuentes.registrar()
    enc = almacen.cargar(encuesta_id)
    cons = consolidar(almacen, encuesta_id, enc)
    resumenes = resumir(enc, cons)
    por_id = {r.elemento.id: r for r in resumenes}
    t = textos_por_defecto(enc, cons, resumenes)
    t.update({k: v for k, v in (textos or almacen.textos_informe(encuesta_id)).items() if v is not None})
    elegidos = graficos_elegidos or {}
    frases = t.get("frases") or {}
    est = _estilos()
    recursos = almacen.recursos(encuesta_id)
    tmp = Path(tempfile.mkdtemp(prefix="informe_"))

    historia = [_p(t["titulo"], est["titulo"])]
    if enc.subtitulo:
        historia.append(_p(enc.subtitulo, est["subtitulo"]))
    if t.get("introduccion"):
        historia += [_p(t["introduccion"], est["base"]), Spacer(1, 3 * mm)]

    # Ficha técnica
    revisadas = sum(1 for d in cons.dudas if cons.respuestas[d.cuestionario][d.pregunta].estado == "revisado")
    ficha = [["Cuestionarios analizados", str(len(cons.validos))],
             ["Fecha del informe", fecha_larga(date.today())]]
    descartados = len(cons.cuestionarios) - len(cons.validos)
    if descartados:
        ficha.append(["Cuestionarios descartados (no cuentan)", str(descartados)])
    if cons.errores:
        ficha.append(["Páginas escaneadas que no se pudieron leer", str(len(cons.errores))])
    if revisadas:
        ficha.append(["Respuestas comprobadas a mano", str(revisadas)])
    if cons.dudas_pendientes:
        ficha.append(["Respuestas dudosas sin revisar (se usa la lectura automática)", str(len(cons.dudas_pendientes))])
    tf = Table(ficha, colWidths=[110 * mm, 50 * mm], hAlign="LEFT")
    tf.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), NORMAL), ("FONTSIZE", (0, 0), (-1, -1), 9.5),
                            ("FONTNAME", (1, 0), (1, -1), NEGRITA), ("BACKGROUND", (0, 0), (-1, -1), GRIS_TABLA),
                            ("LINEBELOW", (0, 0), (-1, -1), 0.6, colors.white),
                            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    historia += [tf, Spacer(1, 2 * mm)] + _como_leer(enc, est) + [Spacer(1, 2 * mm)]

    textos_manuscritos = []
    pendientes: list = []
    for e in enc.elementos:
        if e.tipo == "seccion":
            pendientes.append(_p(e.etiqueta, est["seccion"]))
            continue
        if e.tipo == "texto":
            pendientes.append(_p(e.etiqueta, est["pregunta"]))
            continue
        r = por_id[e.id]
        # Los títulos de sección (y textos) van en el mismo bloque que la pregunta siguiente,
        # para que nunca queden solos al final de una página.
        bloque = pendientes + [_p(e.etiqueta, est["pregunta"])]
        pendientes = []
        base = texto_base(r)
        if base:
            bloque.append(_p(base, est["base_dato"]))
        pocas = aviso_pocas(r)
        if pocas:
            bloque.append(_p(pocas, est["aviso"]))
        if e.tipo == "abierta":
            if r.textos:
                bloque.append(ListFlowable([ListItem(_p(x, est["base"]), leftIndent=8) for x in r.textos],
                                           bulletType="bullet", start="•", leftIndent=10))
            bloque.append(Paragraph(f"<b>Resultado:</b> {escape(frases.get(e.id) or r.frase)}", est["resultado"]))
            if r.n_escritos > len(r.textos):
                textos_manuscritos.append(e.id)
            historia.append(KeepTogether(bloque))
            continue
        colores = graficos.quesito_compacto(r, elegidos.get(e.id))
        if colores:
            # Quesito pequeño a la izquierda y la tabla (que hace de leyenda) a la derecha
            img = graficos.grafico(r, tmp / f"{e.id}.png", elegidos.get(e.id), leyenda=False)
            lado = 50 * mm
            junto = Table([[Image(str(img), width=lado, height=lado), _tabla_pregunta(r, est, colores, 118 * mm)]],
                          colWidths=[lado + 4 * mm, 120 * mm], hAlign="LEFT")
            junto.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                       ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
            bloque.append(junto)
            img = None
        else:
            img = graficos.grafico(r, tmp / f"{e.id}.png", elegidos.get(e.id))
        if img:
            with PILImage.open(img) as im:
                w, h = im.size
            ancho = min(160 * mm, w / 200 * 25.4 * mm)
            alto = ancho * h / w
            if alto > 95 * mm:
                ancho, alto = ancho * 95 * mm / alto, 95 * mm
            bloque.append(Image(str(img), width=ancho, height=alto, hAlign="LEFT"))
            bloque.append(Spacer(1, 2 * mm))
        if not colores:
            bloque += _tabla_pregunta(r, est)
        bloque.append(Paragraph(f"<b>Resultado:</b> {escape(frases.get(e.id) or r.frase)}", est["resultado"]))
        if r.especifique:
            bloque.append(_p("Respuestas escritas: " + "; ".join(r.especifique), est["nota"]))
        if r.n_especifique_sin_transcribir:
            textos_manuscritos.append(e.id)
        if r.n_dudosas:
            bloque.append(_p(f"Incluye {r.n_dudosas} respuesta(s) dudosa(s) sin revisar.", est["nota"]))
        historia.append(KeepTogether(bloque))

    historia += pendientes  # (por si la encuesta termina en un título)

    # Anexo: comentarios escritos a mano sin transcribir
    if t.get("incluir_recortes", True) and textos_manuscritos:
        recortes = []
        for item in cons.textos:
            if item.pregunta not in textos_manuscritos or item.cuestionario in cons.descartados:
                continue
            resp = cons.respuestas[item.cuestionario][item.pregunta]
            ya = resp.texto if item.opcion is None else resp.especifique.get(item.opcion, {}).get("texto")
            if ya:
                continue
            img = recorte_texto(almacen, encuesta_id, item.ref, item.pregunta, item.tipo_texto, item.opcion)
            if img is None:
                continue
            ruta = guardar_png(img, tmp / f"rec_{item.cuestionario}_{item.pregunta}_{item.opcion}.png")
            h, w = img.shape[:2]
            ancho = min(160 * mm, w / 8 * mm)
            e = enc.pregunta(item.pregunta)
            recortes.append(KeepTogether([
                _p(f"{e.numero} {e.texto[:80]} — cuestionario {item.cuestionario}".strip(), est["nota"]),
                Image(str(ruta), width=ancho, height=ancho * h / w, hAlign="LEFT"), Spacer(1, 3 * mm)]))
        if recortes:
            historia += [PageBreak(), _p("Anexo: comentarios escritos a mano", est["seccion"]),
                         _p("Recortes de los cuestionarios escaneados con texto escrito que no se ha transcrito.",
                            est["nota"]), Spacer(1, 3 * mm)] + recortes

    if t.get("conclusiones"):
        historia += [_p("Conclusiones", est["seccion"])]
        for linea in t["conclusiones"].splitlines():
            linea = linea.strip()
            if not linea:
                historia.append(Spacer(1, 2 * mm))
            elif linea.startswith(("- ", "• ", "* ")):
                historia.append(Paragraph("•&nbsp;&nbsp;" + escape(linea[2:]),
                                          ParagraphStyle("vi", est["base"], leftIndent=10, firstLineIndent=-8,
                                                         spaceAfter=1.2 * mm)))
            else:
                historia.append(_p(linea, ParagraphStyle("pc", est["base"], spaceAfter=2 * mm)))
    if t.get("cierre"):
        historia += [Spacer(1, 8 * mm), _p(t["cierre"], est["base"])]

    cab = enc.cabecera
    logos = [recursos / n for n in cab.logos if (recursos / n).exists()]

    def en_pagina(c, doc):
        c.saveState()
        y = 287 * mm
        for i, linea in enumerate(cab.lineas_izquierda[:4]):
            c.setFont(NEGRITA if i == 0 else NORMAL, 7.5)
            c.setFillColor(colors.black if i == 0 else TINTA_2)
            c.drawString(18 * mm, y, linea[:110])
            y -= 3.4 * mm
        x = 192 * mm
        for logo in reversed(logos):
            with PILImage.open(logo) as im:
                w, h = im.size
            alto = 14 * mm
            ancho = min(40 * mm, alto * w / h)
            alto = ancho * h / w
            c.drawImage(str(logo), x - ancho, 291 * mm - alto, ancho, alto, mask="auto", preserveAspectRatio=True)
            x -= ancho + 3 * mm
        c.setStrokeColor(LINEA)
        c.setLineWidth(0.6)
        c.line(18 * mm, 274 * mm, 192 * mm, 274 * mm)
        c.line(18 * mm, 14 * mm, 192 * mm, 14 * mm)
        c.setFont(NORMAL, 8)
        c.setFillColor(TINTA_2)
        if enc.pie:
            c.drawString(18 * mm, 10 * mm, enc.pie)
        c.restoreState()

    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(destino), pagesize=(210 * mm, 297 * mm), leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=28 * mm, bottomMargin=20 * mm, title=t["titulo"], author=cab.lineas_izquierda[0]
                            if cab.lineas_izquierda else "", creator="Encuestas OMR")
    doc.build(historia, onFirstPage=en_pagina, onLaterPages=en_pagina, canvasmaker=_CanvasNumerado)
    return destino
