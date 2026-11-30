"""Hojas con el mismo número (fotocopias de una hoja numerada, PDF impreso dos veces), la misma hoja
escaneada dos veces y caras en blanco del escaneo a doble cara."""

import random

import numpy as np

from encuestas_omr import simulador as sim
from encuestas_omr.formulario_pdf import generar_pdf
from encuestas_omr.proceso import procesar_lote
from encuestas_omr.resultados import consolidar

EID = "cirenc-centro-de-dia-2026"  # 3 páginas por cuestionario


def _plantilla(alm, tmp_path, hojas, dpi=200):
    m = alm.maqueta_actual(EID)
    pdf = generar_pdf(m, tmp_path / f"f{hojas[0]}.pdf", alm.recursos(EID), hojas=hojas)
    return m, sim.rasterizar_pdf(pdf, dpi)


def _rellenar(m, paginas, respuestas, semilla, estilo="boligrafo", dpi=200):
    """Hojas de papel rellenadas (una por cuestionario), todavía sin escanear."""
    rng = np.random.default_rng(semilla)
    return sim.rellenar(paginas, m, respuestas, dpi, sim.ESTILOS[estilo], rng)


def _escanear(hojas, semilla):
    rng, rp = np.random.default_rng(1000 + semilla), random.Random(semilla)
    return [sim.escanear(h, rng, angulo=rp.uniform(-1.2, 1.2)) for h in hojas]


def _subir(alm, imagenes, tmp_path, nombre):
    ruta = sim.guardar_pdf(imagenes, tmp_path / nombre, 200)
    lote = alm.crear_lote(EID, [(nombre, ruta.read_bytes())])
    procesar_lote(alm, EID, lote)
    return lote


def test_fotocopias_de_una_hoja_numerada_cuentan_todas(almacen, tmp_path):
    """Se imprime el nº 1 y se fotocopia: todas las hojas llevan el mismo número."""
    m, paginas = _plantilla(almacen, tmp_path, [1])
    rp = random.Random(5)
    verdad = [sim.respuestas_aleatorias(m, rp) for _ in range(5)]
    papel = [_rellenar(m, paginas, r, k) for k, r in enumerate(verdad)]
    _subir(almacen, sum((_escanear(h, k) for k, h in enumerate(papel[:3])), []), tmp_path, "primera.pdf")
    # Segunda tanda, otro día: dos cuestionarios nuevos y una hoja de la primera escaneada otra vez
    segunda = _escanear(papel[3], 3) + _escanear(papel[4], 4) + _escanear(papel[1], 99)
    _subir(almacen, segunda, tmp_path, "segunda.pdf")

    cons = consolidar(almacen, EID)
    assert len(cons.cuestionarios) == 5
    assert all(c.hoja == 1 and not c.faltan for c in cons.cuestionarios)
    repetidas = [a for a in cons.avisos if a.tipo == "repetida"]
    assert len(repetidas) == 1 and "Las páginas 1, 2, 3" in repetidas[0].texto
    assert any(a.tipo == "numero_repetido" and "5 hojas" in a.texto for a in cons.avisos)
    assert len({c.id for c in cons.cuestionarios}) == 5
    # Cada cuestionario tiene las respuestas de su hoja (la primera pregunta, de respuesta única)
    enc = almacen.cargar(EID)
    p = enc.preguntas[0]
    leidas = sorted(cons.respuestas[c.id][p.id].valor for c in cons.cuestionarios)
    esperadas = sorted((v[p.id][0] if v.get(p.id) else None) for v in verdad)
    assert leidas == esperadas


def test_mismas_respuestas_en_hojas_distintas_no_se_confunden(almacen, tmp_path):
    """Dos personas marcan exactamente lo mismo en hojas con el mismo número: son dos cuestionarios."""
    m, paginas = _plantilla(almacen, tmp_path, [7])
    respuestas = sim.respuestas_aleatorias(m, random.Random(3), prob_blanco=0.0)
    a = _rellenar(m, paginas, respuestas, 1)
    b = _rellenar(m, paginas, respuestas, 2)
    _subir(almacen, _escanear(a, 1) + _escanear(b, 2), tmp_path, "iguales.pdf")
    cons = consolidar(almacen, EID)
    assert len(cons.cuestionarios) == 2
    assert not [x for x in cons.avisos if x.tipo == "repetida"]


def test_pdf_numerado_impreso_dos_veces(almacen, tmp_path):
    m, paginas = _plantilla(almacen, tmp_path, [1, 2, 3])
    P = len(m.paginas)
    rp = random.Random(8)
    for tanda in range(2):
        hojas = []
        for k in range(3):
            hojas += _escanear(_rellenar(m, paginas[k * P:(k + 1) * P], sim.respuestas_aleatorias(m, rp), 10 * tanda + k),
                               10 * tanda + k)
        _subir(almacen, hojas, tmp_path, f"tanda{tanda}.pdf")
    cons = consolidar(almacen, EID)
    assert sorted(c.hoja for c in cons.cuestionarios) == [1, 1, 2, 2, 3, 3]
    assert all(not c.faltan for c in cons.cuestionarios)
    # Los ya existentes conservan su identificador (y con él sus revisiones)
    assert {"N0001", "N0002", "N0003"} <= {c.id for c in cons.cuestionarios}


def test_contar_aparte_lo_que_parecia_la_misma_hoja(almacen, tmp_path):
    m, paginas = _plantilla(almacen, tmp_path, [4])
    hoja = _rellenar(m, paginas, sim.respuestas_aleatorias(m, random.Random(1)), 1)
    _subir(almacen, _escanear(hoja, 1) + _escanear(hoja, 2), tmp_path, "doble.pdf")
    cons = consolidar(almacen, EID)
    assert len(cons.cuestionarios) == 1
    aviso = next(a for a in cons.avisos if a.tipo == "repetida")
    assert len(aviso.paginas) == 2
    rev = almacen.revisiones(EID)
    rev["contar_aparte"].append(aviso.clave)
    almacen.guardar_revisiones(EID, rev)
    assert len(consolidar(almacen, EID).cuestionarios) == 2


def test_caras_en_blanco_del_escaneo_a_doble_cara(almacen, tmp_path):
    m, paginas = _plantilla(almacen, tmp_path, [1, 2])
    P = len(m.paginas)
    rp, rng = random.Random(2), np.random.default_rng(2)
    blanca = np.full_like(paginas[0], 250)
    escaneo = []
    for k in range(2):
        for hoja in _escanear(_rellenar(m, paginas[k * P:(k + 1) * P], sim.respuestas_aleatorias(m, rp), k), k):
            escaneo += [hoja, sim.escanear(blanca, rng, angulo=0.4)]  # cada cara impresa, con su dorso en blanco
    lote = _subir(almacen, escaneo, tmp_path, "doble_cara.pdf")
    lectura = almacen.lectura(EID, lote)
    assert sum(r.en_blanco for r in lectura) == 2 * P
    assert not [r for r in lectura if r.error]
    meta = next(x for x in almacen.lotes(EID) if x["id"] == lote)
    assert meta["errores"] == 0 and meta["en_blanco"] == 2 * P
    cons = consolidar(almacen, EID)
    assert len(cons.cuestionarios) == 2 and not cons.errores and len(cons.en_blanco) == 2 * P


def test_lecturas_de_versiones_anteriores(almacen, tmp_path):
    """Lotes leídos con la versión anterior (sin miniaturas de las marcas ni páginas en blanco)."""
    import json

    m, paginas = _plantilla(almacen, tmp_path, [1])
    rp = random.Random(4)
    papel = [_rellenar(m, paginas, sim.respuestas_aleatorias(m, rp), k) for k in range(3)]
    lote = _subir(almacen, sum((_escanear(h, k) for k, h in enumerate(papel)), []) + _escanear(papel[0][:1], 50), tmp_path,
                  "antiguo.pdf")
    ruta = almacen.ruta_lote(EID, lote) / "lectura.json"
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    for pagina in datos:
        pagina.pop("en_blanco", None)
        for campo in pagina["campos"]:
            campo.pop("trazos", None)
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    cons = consolidar(almacen, EID)
    assert len(cons.cuestionarios) == 3  # tres hojas distintas con el nº 1
    # La primera página del primer cuestionario, escaneada otra vez: se reconoce por la tinta
    assert [a.tipo for a in cons.avisos].count("repetida") == 1
