"""Resultados por grupos, comparación con otra encuesta e informe en Word."""



from conftest import hojas_rellenas
from encuestas_omr import simulador as sim
from encuestas_omr.comparar import emparejar
from encuestas_omr.exportar import exportar_excel
from encuestas_omr.grupos import Filtro, aplicar_filtro, tablas_por_grupos
from encuestas_omr.informe_datos import preparar
from encuestas_omr.informe_pdf import generar_informe
from encuestas_omr.informe_word import generar_informe_word
from encuestas_omr.proceso import procesar_lote
from encuestas_omr.resultados import consolidar

EID = "cirenc-familiares-2026"


def _subir(alm, eid, tmp_path, n, semilla, primera=1):
    m = alm.maqueta_actual(eid)
    imagenes, verdad = hojas_rellenas(m, alm.recursos(eid), tmp_path, n=n, primera_hoja=primera, semilla=semilla,
                                      prob_blanco=0.0)
    ruta = sim.guardar_pdf(imagenes, tmp_path / f"esc_{eid}_{semilla}.pdf", 200)
    lote = alm.crear_lote(eid, [(ruta.name, ruta.read_bytes())])
    procesar_lote(alm, eid, lote)
    return verdad


def test_grupo_y_tablas_por_grupos(almacen, tmp_path):
    verdad = _subir(almacen, EID, tmp_path, 8, 21)
    enc = almacen.cargar(EID)
    p = next(e for e in enc.preguntas if e.tipo == "unica")
    cons = consolidar(almacen, EID, enc)
    opcion = verdad[1][p.id][0]
    esperados = sum(1 for v in verdad.values() if v.get(p.id) == [opcion])
    grupo = aplicar_filtro(cons, enc, Filtro(p.id, [opcion]))
    assert len(grupo.validos) == esperados and grupo.grupo
    assert len(cons.validos) == 8  # el original no cambia
    tablas = tablas_por_grupos(enc, cons, p.id)
    assert tablas and all(df.shape[1] == len(p.opciones) + 2 for _, df in tablas)  # etiqueta + Todas + grupos


def test_comparacion_con_el_anio_anterior_e_informes(almacen, tmp_path):
    anterior = almacen.duplicar(EID, subtitulo="Año 2025")
    _subir(almacen, anterior.id, tmp_path, 6, 31)
    _subir(almacen, EID, tmp_path, 8, 32)
    enc = almacen.cargar(EID)
    assert len(emparejar(enc, almacen.cargar(anterior.id))) == len(enc.preguntas)
    textos = almacen.textos_informe(EID)
    textos["comparar_con"] = anterior.id
    almacen.guardar_textos_informe(EID, textos)
    datos = preparar(almacen, EID)
    assert datos.comparaciones and datos.evolucion()
    assert any(dato == "Comparación con" for dato, _ in datos.ficha)
    assert all(c.frase.startswith("Respecto a «") for c in datos.comparaciones.values())

    p = next(e for e in enc.preguntas if e.tipo == "unica")
    filtro = Filtro(p.id, list(range(len(p.opciones) // 2 + 1)))
    pdf = generar_informe(almacen, EID, tmp_path / "informe.pdf", filtro=filtro)
    docx = generar_informe_word(almacen, EID, tmp_path / "informe.docx", filtro=filtro)
    assert pdf.stat().st_size > 50_000 and docx.stat().st_size > 50_000
    import docx as python_docx

    doc = python_docx.Document(str(docx))
    titulos = [par.text for par in doc.paragraphs if par.style.name.startswith("Heading")]
    assert "Cómo leer este informe" in titulos
    assert any(t.startswith("Evolución respecto a") for t in titulos)
    assert any("Solo el grupo" in par.text for par in doc.paragraphs)
    assert doc.inline_shapes  # gráficos

    xlsx = exportar_excel(almacen, EID, tmp_path / "r.xlsx", filtro=filtro)
    import openpyxl

    libro = openpyxl.load_workbook(xlsx)
    assert {"Ficha", "Resumen", "Respuestas", "Comparación"} <= set(libro.sheetnames)
