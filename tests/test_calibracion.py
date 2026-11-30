"""La herramienta de la prueba con escaneos reales: se simula una persona que sigue las instrucciones."""

import sys
from pathlib import Path

import numpy as np

from encuestas_omr import simulador as sim
from encuestas_omr.formulario_pdf import generar_pdf
from encuestas_omr.maquetacion import CASILLA_MM, PX_MM

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "herramientas"))
import calibracion  # noqa: E402

ESTILOS = {"boligrafo": "boligrafo", "lapiz": "lapiz", "lapiz_claro": "lapiz_claro", "tick_lapiz": "tick_lapiz",
           "tick": "tick", "x_pequena": "x_pequena", "x_grande": "temblor", "correccion": "boligrafo",
           "circulo": "circulo", "dos": "boligrafo", "raya": "tick"}


def _rellenar_segun_plan(m, paginas, plan, hoja, dpi, rng):
    esc = dpi / 25.4 / PX_MM
    margen = (CASILLA_MM * PX_MM - 24) / 2
    lado = CASILLA_MM * PX_MM * esc
    salida = []
    for img, pag in zip(paginas, m.paginas):
        img = img.copy()
        for c in pag.campos:
            p = next(x for x in plan if x["hoja"] == hoja and x["clave"] == c["clave"])
            for k, estilo in [(k, ESTILOS.get(p["estilo"])) for k in p["marcar"]] + \
                             [(k, "relleno") for k in p["rellenar"]]:
                if not estilo:
                    continue
                x, y = c["casillas"][k]
                cx = (x - margen + CASILLA_MM * PX_MM / 2) * esc
                cy = (y - margen + CASILLA_MM * PX_MM / 2) * esc
                forma = sim.EstiloMarca("relleno", 50) if estilo == "relleno" else sim.ESTILOS[estilo]
                sim.dibujar_marca(img, cx, cy, lado, forma, rng)
        salida.append(img)
    return salida


def test_prueba_de_lectura_simulada(tmp_path):
    m, plan = calibracion.cargar()
    assert len(plan) == 3 * sum(len(p.campos) for p in m.paginas)
    pdf = generar_pdf(m, tmp_path / "hojas.pdf", calibracion.RAIZ / "ejemplos" / "logos", hojas=calibracion.HOJAS)
    paginas = sim.rasterizar_pdf(pdf, 200)
    rng = np.random.default_rng(3)
    P = len(m.paginas)
    escaneo = []
    for k, hoja in enumerate(calibracion.HOJAS):
        for img in _rellenar_segun_plan(m, paginas[k * P:(k + 1) * P], plan, hoja, 200, rng):
            escaneo += [sim.escanear(img, rng, angulo=0.8), sim.escanear(np.full_like(img, 250), rng)]
    ruta = sim.guardar_pdf(escaneo, tmp_path / "escaneo.pdf", 200)
    r = calibracion.comprobar([ruta])
    assert r["en_blanco"] == 3 * P and not r["errores"]
    assert r["mal"] == 0
    assert r["bien"] + r["duda_esperada"] + r["duda"] == len(plan)


def test_generar_kit(tmp_path, monkeypatch):
    monkeypatch.setattr(calibracion, "DATOS", tmp_path / "datos")
    ruta = calibracion.generar(tmp_path)
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(ruta))
    assert len(doc) >= 2 + 2 * len(calibracion.HOJAS)
    doc.close()
    assert (tmp_path / "datos" / "plan.json").exists()
