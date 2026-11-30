"""Copias de seguridad, papelera de lotes, carpeta de datos compartida, paquetes y versiones."""

import zipfile

from encuestas_omr import almacen as mod_almacen
from encuestas_omr import mantenimiento
from encuestas_omr.almacen import Almacen

EID = "cirenc-familiares-2026"


def test_copias_de_seguridad(almacen):
    assert mantenimiento.copia_necesaria(almacen.raiz)
    for _ in range(4):
        ruta = mantenimiento.hacer_copia(almacen.raiz)
    assert len(mantenimiento.copias(almacen.raiz)) == mantenimiento.COPIAS_A_CONSERVAR
    with zipfile.ZipFile(ruta) as z:
        nombres = z.namelist()
    assert f"encuestas/{EID}/encuesta.json" in nombres
    assert not any(n.startswith("copias_de_seguridad") for n in nombres)
    assert not mantenimiento.copia_necesaria(almacen.raiz)  # recién hecha


def test_lote_borrado_va_a_la_papelera_y_no_se_reutiliza_su_numero(almacen):
    lote = almacen.crear_lote(EID, [("a.pdf", b"%PDF-1.4 prueba")])
    destino = almacen.borrar_lote(EID, lote)
    assert destino.exists() and (destino / "originales" / "a.pdf").exists()
    assert almacen.lotes(EID) == []
    assert almacen.crear_lote(EID, [("b.pdf", b"%PDF-1.4 otra")]) == "L002"


def test_archivo_ya_subido(almacen):
    lote = almacen.crear_lote(EID, [("a.pdf", b"contenido 1")])
    assert almacen.lote_con_archivo(EID, b"contenido 1") == lote
    assert almacen.lote_con_archivo(EID, b"contenido 2") is None


def test_carpeta_de_datos_compartida(almacen, tmp_path, monkeypatch):
    monkeypatch.setenv("ENCUESTAS_OMR_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.delenv("ENCUESTAS_OMR_DATOS", raising=False)
    compartida = tmp_path / "OneDrive" / "Encuestas CIRENC"
    texto = mod_almacen.cambiar_carpeta_datos(compartida, almacen.raiz, copiar=True)
    assert "copiado" in texto
    assert mod_almacen.carpeta_datos_por_defecto() == compartida
    assert EID in Almacen(compartida).ids()
    # En el segundo ordenador la carpeta ya tiene datos: se usa tal cual
    otra_config = tmp_path / "config2.json"
    monkeypatch.setenv("ENCUESTAS_OMR_CONFIG", str(otra_config))
    vacia = tmp_path / "vacía"
    Almacen(vacia)
    assert "ya tenía encuestas" in mod_almacen.cambiar_carpeta_datos(compartida, vacia, copiar=True)


def test_paquete_para_otro_ordenador(almacen, tmp_path):
    almacen.maqueta_actual(EID)
    almacen.crear_lote(EID, [("a.pdf", b"%PDF escaneo")])
    paquete = almacen.exportar_paquete(EID, con_escaneos=True)
    ligero = almacen.exportar_paquete(EID, con_escaneos=False)
    assert len(ligero) < len(paquete)
    otro = Almacen(tmp_path / "otro ordenador")
    nuevo, copia = otro.importar_paquete(paquete)
    assert nuevo == EID and not copia
    assert otro.huellas(EID) == almacen.huellas(EID)  # puede leer las hojas impresas en el primero
    assert [m["id"] for m in otro.lotes(EID)] == ["L001"]
    # Importar otra vez: copia aparte, sin mezclar
    nuevo2, copia2 = otro.importar_paquete(ligero)
    assert copia2 and nuevo2 != EID and otro.cargar(nuevo2).id == nuevo2 and not otro.lotes(nuevo2)


def test_aviso_de_uso_desde_otro_ordenador(almacen, monkeypatch):
    assert almacen.marcar_en_uso(EID) == []
    carpeta = almacen.ruta(EID) / "en_uso"
    (carpeta / "portatil-de-ana.json").write_text(
        '{"equipo": "PORTATIL-DE-ANA", "hora": "%s"}' % __import__("datetime").datetime.now().isoformat(),
        encoding="utf-8")
    assert almacen.marcar_en_uso(EID) == ["PORTATIL-DE-ANA"]


def test_versiones():
    assert mantenimiento.es_mas_nueva("1.10.0", "1.9.3")
    assert mantenimiento.es_mas_nueva("v2.0.0", "1.9.9")
    assert not mantenimiento.es_mas_nueva("1.1.0", "1.1.0")
    assert not mantenimiento.es_mas_nueva("raro", "1.0.0")
