"""Prueba de lectura con escaneos reales (impresora y escáner de la asociación).

1. Generar las hojas de la prueba: instrucciones + 3 cuestionarios numerados (9001, 9002 y 9003). En las
   instrucciones se dice qué casilla marcar y cómo (bolígrafo, lápiz, ticks, correcciones, círculos…):

       python herramientas/calibracion.py generar [carpeta]

2. Imprimirlas, rellenarlas siguiendo las instrucciones, escanearlas como se hace normalmente y medir
   cómo se han leído (bien, dudosa para revisar o MAL leída sin avisar):

       python herramientas/calibracion.py comprobar escaneo.pdf [más archivos…]

La versión impresa (maqueta) y el plan de marcas se guardan en herramientas/calibracion/, así que la
comprobación vale aunque después cambie el programa.
"""

from __future__ import annotations

import json
import statistics
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from encuestas_omr.maquetacion import Maqueta  # noqa: E402

DATOS = RAIZ / "herramientas" / "calibracion"
EID = "cirenc-familiares-2026"
HOJAS = [9001, 9002, 9003]

# Marcas de la tercera hoja (las difíciles), en este orden y repitiendo
DIFICILES = [
    ("tick", "✓ (visto bueno) con bolígrafo", "ok"),
    ("x_pequena", "X pequeña, en el centro de la casilla", "ok"),
    ("x_grande", "X grande, que se sale un poco de la casilla", "ok"),
    ("correccion", "Rellenar entera la casilla «{rellenar}» (como si fuera un error) y marcar con X «{marcar}»", "ok"),
    ("circulo", "Rodear la casilla con un círculo, sin hacer X", "duda_o_ok"),
    ("dos", "Marcar con X dos casillas: «{marcar}» y «{otra}»", "duda"),
    ("raya", "Una raya inclinada (/) dentro de la casilla", "ok"),
    ("blanco", "Dejar la pregunta en blanco", "ok"),
]


def _etiqueta(enc, campo: dict, k: int) -> str:
    e = enc.pregunta(campo["pregunta"])
    if campo["tipo"] == "escala":
        return (list(e.valores) + list(e.extras))[k]
    return e.opciones[k]


def _nombre_campo(enc, campo: dict) -> str:
    e = enc.pregunta(campo["pregunta"])
    nombre = f"{e.numero} {e.texto}".strip()
    nombre = nombre if len(nombre) <= 70 else nombre[:68].rstrip() + "…"
    if campo["tipo"] == "escala" and e.filas[campo["fila"]]:
        nombre += f" → fila «{e.filas[campo['fila']]}»"
    return nombre


def crear_plan(maqueta: Maqueta, enc) -> list[dict]:
    """Qué marcar en cada casilla de las tres hojas de la prueba."""
    plan = []
    campos = [(p.indice, c) for p in maqueta.paginas for c in p.campos]
    for hoja in HOJAS:
        for i, (indice, c) in enumerate(campos):
            n = len(c["casillas"])
            k = (i * 2 + hoja) % n
            entrada = {"hoja": hoja, "indice": indice, "clave": c["clave"], "pregunta": _nombre_campo(enc, c),
                       "marcar": [k], "rellenar": [], "estilo": "", "como": "", "esperado": "ok"}
            if hoja == 9001:
                entrada.update(estilo="boligrafo", como="X con bolígrafo")
            elif hoja == 9002:
                variantes = {3: ("blanco", "Dejar la pregunta en blanco"),
                             6: ("lapiz_claro", "X con lápiz, muy suave (apretando poco)"),
                             9: ("tick_lapiz", "✓ (visto bueno) con lápiz")}
                estilo, como = variantes.get(i, ("lapiz", "X con lápiz"))
                entrada.update(estilo=estilo, como=como)
            else:
                estilo, como, esperado = DIFICILES[i % len(DIFICILES)]
                otra = (k + 1) % n
                if estilo == "correccion":
                    entrada["rellenar"] = [otra]
                if estilo == "dos":
                    entrada["marcar"] = [k, otra]
                entrada.update(estilo=estilo, esperado=esperado,
                               como=como.format(rellenar=_etiqueta(enc, c, otra), marcar=_etiqueta(enc, c, k),
                                                otra=_etiqueta(enc, c, otra)))
            if entrada["estilo"] == "blanco":
                entrada["marcar"] = []
            entrada["marcar_txt"] = " y ".join(f"«{_etiqueta(enc, c, x)}»" for x in entrada["marcar"]) or "—"
            plan.append(entrada)
    return plan


def _instrucciones_pdf(plan: list[dict], destino: Path) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from encuestas_omr import fuentes
    from encuestas_omr.fuentes import NEGRITA, NORMAL

    fuentes.registrar()
    base = ParagraphStyle("b", fontName=NORMAL, fontSize=9.5, leading=12.5)
    titulo = ParagraphStyle("t", base, fontName=NEGRITA, fontSize=15, leading=19, spaceAfter=3 * mm)
    h2 = ParagraphStyle("h", base, fontName=NEGRITA, fontSize=12, leading=15, spaceBefore=3 * mm, spaceAfter=2 * mm)
    celda = ParagraphStyle("c", base, fontSize=8.5, leading=10.5)
    historia = [
        Paragraph("Prueba de lectura con vuestra impresora y vuestro escáner", titulo),
        Paragraph("Con esta prueba se ajusta el programa a vuestras hojas reales. Son 10 minutos:", base),
        Spacer(1, 2 * mm),
    ]
    pasos = [
        "Imprime este archivo entero <b>a tamaño real (100 %)</b>, como imprimís normalmente los cuestionarios "
        "(a doble cara si lo hacéis así).",
        "Rellena los tres cuestionarios (nº 9001, 9002 y 9003) siguiendo las tablas de abajo, con el bolígrafo y "
        "el lápiz que usaría cualquier persona. No hace falta escribir nada en los comentarios.",
        "Escanea las hojas de los tres cuestionarios <b>como lo hacéis siempre</b> (mismo escáner y mismos ajustes), "
        "en un PDF. Si podéis, escanéalas también una segunda vez a 300 ppp.",
        "Envía el PDF (o los PDF) para analizarlos. <b>No hace falta subirlos al programa.</b>",
    ]
    for k, texto in enumerate(pasos, start=1):
        historia.append(Paragraph(f"<b>{k}.</b> {texto}", ParagraphStyle(f"p{k}", base, leftIndent=12,
                                                                          firstLineIndent=-12, spaceAfter=1.5 * mm)))
    nombres = {9001: "Cuestionario nº 9001: todo con bolígrafo",
               9002: "Cuestionario nº 9002: con lápiz",
               9003: "Cuestionario nº 9003: marcas difíciles (las que a veces hace la gente)"}
    for hoja in HOJAS:
        historia += [PageBreak() if hoja != HOJAS[0] else Spacer(1, 3 * mm), Paragraph(nombres[hoja], h2)]
        filas = [["Pág.", "Pregunta", "Qué marcar", "Cómo"]]
        for e in (x for x in plan if x["hoja"] == hoja):
            filas.append([str(e["indice"] + 1), Paragraph(e["pregunta"], celda), Paragraph(e["marcar_txt"], celda),
                          Paragraph(e["como"], celda)])
        t = Table(filas, colWidths=[10 * mm, 78 * mm, 32 * mm, 54 * mm], repeatRows=1)
        t.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, 0), NEGRITA), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f0efec")),
                               ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#c3c2b7")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        historia.append(t)
    doc = SimpleDocTemplate(str(destino), pagesize=(210 * mm, 297 * mm), leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm, title="Prueba de lectura")
    doc.build(historia)
    return destino


def generar(carpeta: Path) -> Path:
    """Crea «Prueba de lectura.pdf» (instrucciones + hojas) y guarda la maqueta y el plan para comprobarla."""
    import pypdfium2 as pdfium

    from encuestas_omr.almacen import Almacen
    from encuestas_omr.formulario_pdf import generar_pdf

    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        alm = Almacen(Path(tmp) / "datos")
        alm.instalar_ejemplos()
        enc = alm.cargar(EID)
        m = alm.maqueta_actual(EID)
        plan = crear_plan(m, enc)
        DATOS.mkdir(parents=True, exist_ok=True)
        m.guardar(DATOS / "maqueta.json")
        (DATOS / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
        instrucciones = _instrucciones_pdf(plan, Path(tmp) / "instrucciones.pdf")
        hojas = generar_pdf(m, Path(tmp) / "hojas.pdf", alm.recursos(EID), hojas=HOJAS)
        final = pdfium.PdfDocument.new()
        for parte in (instrucciones, hojas):
            doc = pdfium.PdfDocument(str(parte))
            final.import_pages(doc)
            doc.close()
        destino = carpeta / "Prueba de lectura.pdf"
        final.save(str(destino))
        final.close()
    return destino


def cargar() -> tuple[Maqueta, list[dict]]:
    return Maqueta.cargar(DATOS / "maqueta.json"), json.loads((DATOS / "plan.json").read_text(encoding="utf-8"))


def comprobar(archivos: list[Path]) -> dict:
    """Lee los escaneos de la prueba y los compara con el plan. Devuelve el resumen (y lo imprime)."""
    from encuestas_omr.lector import Lector, paginas_de_archivo

    m, plan = cargar()
    por_clave = {(x["hoja"], x["clave"]): x for x in plan}
    resultado = {"bien": 0, "duda_esperada": 0, "duda": 0, "mal": 0, "paginas": 0, "en_blanco": 0, "errores": [],
                 "detalle": [], "tinta": {}}
    with tempfile.TemporaryDirectory() as tmp:
        lector = Lector(lambda h: m if h == m.huella else None, m, Path(tmp))
        for archivo in archivos:
            for origen, gris in paginas_de_archivo(Path(archivo)):
                resultado["paginas"] += 1
                res, _ = lector.leer_pagina(gris, origen)
                if res.en_blanco:
                    resultado["en_blanco"] += 1
                    continue
                if res.error or res.hoja not in HOJAS:
                    resultado["errores"].append(f"{origen}: {res.error or 'no es una hoja de la prueba'}")
                    continue
                for c in res.campos:
                    p = por_clave.get((res.hoja, c.clave))
                    if p is None:
                        continue
                    for k in p["marcar"]:
                        resultado["tinta"].setdefault(p["estilo"], []).append(c.tinta[k])
                    if c.estado == "dudoso":
                        clase = "duda_esperada" if p["esperado"] in ("duda", "duda_o_ok") else "duda"
                    elif p["esperado"] == "duda":
                        clase = "mal"  # tenía que avisar y no lo ha hecho
                    else:
                        clase = "bien" if sorted(c.seleccion) == sorted(p["marcar"]) else "mal"
                    resultado[clase] += 1
                    resultado["detalle"].append((res.hoja, p["pregunta"], p["como"], p["marcar_txt"],
                                                 c.seleccion, c.estado, c.motivo, clase, origen))
    total = sum(resultado[k] for k in ("bien", "duda_esperada", "duda", "mal"))
    print(f"Páginas: {resultado['paginas']} ({resultado['en_blanco']} en blanco, {len(resultado['errores'])} sin leer)")
    print(f"Casillas comprobadas: {total} de {len(plan)}")
    print(f"  bien leídas:                 {resultado['bien']}")
    print(f"  dudosas, como se esperaba:   {resultado['duda_esperada']}")
    print(f"  dudosas (para revisar):      {resultado['duda']}")
    print(f"  MAL LEÍDAS SIN AVISAR:       {resultado['mal']}")
    for linea in resultado["errores"]:
        print("  sin leer:", linea)
    for hoja, preg, como, marcar, sel, estado, motivo, clase, origen in resultado["detalle"]:
        if clase in ("mal", "duda"):
            print(f"  [{clase}] nº {hoja} · {preg} · {como} · tenía que ser {marcar} · leído {sel} ({estado}: "
                  f"{motivo}) · {origen}")
    print("Tinta de las casillas marcadas, por tipo de marca (mín / mediana):")
    for estilo, valores in sorted(resultado["tinta"].items()):
        print(f"  {estilo:12s} {min(valores):.3f} / {statistics.median(valores):.3f}  ({len(valores)} casillas)")
    return resultado


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "generar":
        print(generar(Path(sys.argv[2]) if len(sys.argv) > 2 else Path.cwd()))
    elif len(sys.argv) >= 3 and sys.argv[1] == "comprobar":
        comprobar([Path(a) for a in sys.argv[2:]])
    else:
        print(__doc__)
