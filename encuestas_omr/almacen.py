"""Almacenamiento en disco de encuestas, versiones impresas, escaneos y revisiones.

Todo se guarda en archivos dentro de la carpeta de datos (por defecto ``datos/``
junto al programa), para que se pueda copiar o hacer copia de seguridad sin más:

    datos/encuestas/<id>/
        encuesta.json              definición de la encuesta
        recursos/                  logos
        maquetas/<huella>.json     cada versión impresa (para leer sus hojas siempre bien)
        impresiones.json           registro de PDF generados y números de cuestionario usados
        lotes/<lote>/              cada tanda de escaneos subida
            originales/            archivos tal cual se subieron
            paginas/0001.jpg ...   páginas enderezadas
            lote.json              datos del lote
            lectura.json           resultado de la lectura de cada página
        revisiones.json            correcciones manuales y transcripciones
        informe.json               textos editados del informe
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import socket
import zipfile
from datetime import datetime
from pathlib import Path

from .lector import ResultadoPagina
from .maquetacion import Maqueta, maquetar
from .modelo import Encuesta, asignar_ids, slug

RAIZ_PROGRAMA = Path(__file__).resolve().parent.parent
CARPETA_EJEMPLOS = RAIZ_PROGRAMA / "ejemplos"


NOMBRE_CARPETA_DATOS = "Encuestas CIRENC"


def _documentos_windows() -> Path:
    """Carpeta «Documentos» real del usuario (también si está en OneDrive)."""
    try:
        import ctypes
        from ctypes import wintypes

        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:  # 5 = Mis documentos
            return Path(buf.value)
    except Exception:
        pass
    return Path.home() / "Documents"


# --------------------------------------------------------------------------- configuración
def ruta_config() -> Path:
    """Archivo de configuración de este ordenador (por ejemplo, la carpeta de datos elegida)."""
    if os.environ.get("ENCUESTAS_OMR_CONFIG"):
        return Path(os.environ["ENCUESTAS_OMR_CONFIG"])
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / NOMBRE_CARPETA_DATOS / "config.json"
    return Path.home() / ".config" / "encuestas_omr" / "config.json"


def leer_config() -> dict:
    try:
        return json.loads(ruta_config().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def guardar_config(cambios: dict) -> None:
    datos = leer_config()
    datos.update(cambios)
    _escribir_json(ruta_config(), datos)


def sugerencias_carpeta() -> list[tuple[str, Path]]:
    """Carpetas en la nube de este ordenador donde tiene sentido compartir los datos."""
    res = []
    for var, nombre in (("OneDriveCommercial", "OneDrive (trabajo)"), ("OneDrive", "OneDrive")):
        if os.environ.get(var) and Path(os.environ[var]).exists():
            ruta = Path(os.environ[var]) / NOMBRE_CARPETA_DATOS
            if all(ruta != r for _, r in res):
                res.append((nombre, ruta))
    for unidad in ("G:\\Mi unidad", "G:\\My Drive"):
        if os.name == "nt" and Path(unidad).exists():
            res.append(("Google Drive", Path(unidad) / NOMBRE_CARPETA_DATOS))
            break
    return res


def tiene_datos(raiz: Path) -> bool:
    carpeta = Path(raiz) / "encuestas"
    return carpeta.exists() and any((p / "encuesta.json").exists() for p in carpeta.iterdir())


def cambiar_carpeta_datos(nueva: Path, actual: Path | None, copiar: bool = True) -> str:
    """Pasa a usar otra carpeta de datos en este ordenador. Si está vacía y ``copiar``, copia los datos
    actuales. Si ya tiene datos (p. ej., la carpeta compartida que preparó otra persona), se usa tal cual.
    Devuelve un texto que explica lo que se ha hecho."""
    nueva = Path(nueva).expanduser()
    nueva.mkdir(parents=True, exist_ok=True)
    prueba = nueva / ".prueba_escritura"
    prueba.write_text("ok", encoding="utf-8")  # falla aquí si no se puede escribir
    prueba.unlink()
    if tiene_datos(nueva):
        mensaje = "Esta carpeta ya tenía encuestas: se usan tal cual."
        if actual and tiene_datos(actual) and Path(actual).resolve() != nueva.resolve():
            mensaje += f" Tus datos anteriores siguen en {actual}."
    elif copiar and actual and tiene_datos(actual) and Path(actual).resolve() != nueva.resolve():
        shutil.copytree(actual, nueva, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("copias_de_seguridad", "papelera", "cache_omr", "en_uso"))
        mensaje = f"Se han copiado tus datos a la carpeta nueva. Los anteriores siguen en {actual}."
    else:
        mensaje = "Se usará esta carpeta (vacía)."
    guardar_config({"carpeta_datos": str(nueva)})
    return mensaje


def carpeta_datos_por_defecto() -> Path:
    """Dónde se guardan las encuestas, escaneos y resultados.

    1. La variable de entorno ``ENCUESTAS_OMR_DATOS``, si existe.
    2. La carpeta elegida en el programa (configuración de este ordenador), si existe.
    3. Una carpeta ``datos`` junto al programa, si ya existe (instalaciones antiguas).
    3. En Windows, ``Documentos\\Encuestas CIRENC`` (fácil de encontrar y de copiar, y no se
       pierde al actualizar o desinstalar el programa).
    4. En otros sistemas, ``datos`` junto al programa.
    """
    if os.environ.get("ENCUESTAS_OMR_DATOS"):
        return Path(os.environ["ENCUESTAS_OMR_DATOS"])
    elegida = leer_config().get("carpeta_datos")
    if elegida and Path(elegida).exists():
        return Path(elegida)
    junto_al_programa = RAIZ_PROGRAMA / "datos"
    if junto_al_programa.exists():
        return junto_al_programa
    if os.name == "nt":
        return _documentos_windows() / NOMBRE_CARPETA_DATOS
    return junto_al_programa


def _leer_json(ruta: Path, por_defecto):
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return por_defecto


def _escribir_json(ruta: Path, datos) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(ruta.suffix + ".tmp")
    temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporal, ruta)  # escritura atómica: no deja archivos a medias


class Almacen:
    def __init__(self, raiz: Path | None = None):
        self.raiz = Path(raiz) if raiz else carpeta_datos_por_defecto()
        self.dir_encuestas = self.raiz / "encuestas"
        self.dir_encuestas.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ encuestas
    def ruta(self, id_: str) -> Path:
        return self.dir_encuestas / id_

    def recursos(self, id_: str) -> Path:
        r = self.ruta(id_) / "recursos"
        r.mkdir(parents=True, exist_ok=True)
        return r

    def ids(self) -> list[str]:
        return sorted(p.name for p in self.dir_encuestas.iterdir() if (p / "encuesta.json").exists())

    def listar(self) -> list[dict]:
        res = []
        for id_ in self.ids():
            d = _leer_json(self.ruta(id_) / "encuesta.json", {})
            res.append({"id": id_, "titulo": d.get("titulo", id_), "subtitulo": d.get("subtitulo", "")})
        return res

    def existe(self, id_: str) -> bool:
        return (self.ruta(id_) / "encuesta.json").exists()

    def cargar(self, id_: str) -> Encuesta:
        return Encuesta.cargar(self.ruta(id_) / "encuesta.json")

    def guardar(self, enc: Encuesta) -> None:
        asignar_ids(enc)
        enc.guardar(self.ruta(enc.id) / "encuesta.json")

    def id_libre(self, base: str) -> str:
        base = slug(base)
        candidato, n = base, 2
        while self.ruta(candidato).exists():
            candidato, n = f"{base}-{n}", n + 1
        return candidato

    def crear(self, titulo: str, subtitulo: str = "") -> Encuesta:
        enc = Encuesta(id=self.id_libre(f"{titulo} {subtitulo}"), titulo=titulo, subtitulo=subtitulo)
        self.guardar(enc)
        return enc

    def duplicar(self, id_: str, titulo: str | None = None, subtitulo: str | None = None) -> Encuesta:
        """Copia la definición y los logos (no los escaneos ni resultados)."""
        enc = self.cargar(id_)
        if titulo is not None:
            enc.titulo = titulo
        if subtitulo is not None:
            enc.subtitulo = subtitulo
        enc.id = self.id_libre(f"{enc.titulo} {enc.subtitulo}")
        self.guardar(enc)
        origen = self.ruta(id_) / "recursos"
        if origen.exists():
            shutil.copytree(origen, self.recursos(enc.id), dirs_exist_ok=True)
        return enc

    def borrar(self, id_: str) -> Path:
        """Mueve la encuesta (con todos sus datos) a la papelera, no la elimina."""
        destino = self.raiz / "papelera" / f"{id_}_{datetime.now():%Y%m%d-%H%M%S}"
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(self.ruta(id_)), destino)
        return destino

    def importar(self, datos: dict, carpeta_logos: Path | None = None) -> Encuesta:
        enc = Encuesta.from_dict(datos)
        if self.existe(enc.id):
            enc.id = self.id_libre(enc.id)
        self.guardar(enc)
        if carpeta_logos:
            for nombre in enc.cabecera.logos:
                if (carpeta_logos / nombre).exists():
                    shutil.copy2(carpeta_logos / nombre, self.recursos(enc.id) / nombre)
        return enc

    def instalar_ejemplos(self, solo_si_vacio: bool = True) -> list[str]:
        if solo_si_vacio and self.ids():
            return []
        nuevos = []
        for ruta in sorted(CARPETA_EJEMPLOS.glob("*.json")):
            datos = json.loads(ruta.read_text(encoding="utf-8"))
            if self.existe(datos["id"]):
                continue
            nuevos.append(self.importar(datos, CARPETA_EJEMPLOS / "logos").id)
        return nuevos

    # ------------------------------------------------------------------ pasar una encuesta a otro ordenador
    def exportar_paquete(self, id_: str, con_escaneos: bool = True) -> bytes:
        """La encuesta completa en un .zip: definición, logos, versiones impresas y, si se quiere, escaneos,
        lecturas, revisiones e informes. Con ella el otro ordenador puede leer las hojas impresas aquí."""
        base = self.ruta(id_)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            enc = self.cargar(id_)
            z.writestr("paquete.json", json.dumps({"id": id_, "titulo": enc.titulo, "subtitulo": enc.subtitulo,
                                                    "fecha": datetime.now().isoformat(timespec="seconds"),
                                                    "con_escaneos": con_escaneos}, ensure_ascii=False))
            for carpeta, subcarpetas, archivos in os.walk(base):
                rel = Path(carpeta).relative_to(base)
                subcarpetas[:] = [d for d in subcarpetas if d not in ("cache_omr", "en_uso")
                                  and (con_escaneos or not (rel == Path(".") and d in ("lotes", "informes")))]
                for nombre in archivos:
                    if nombre.endswith(".tmp"):
                        continue
                    if not con_escaneos and rel == Path(".") and nombre == "revisiones.json":
                        continue
                    z.write(Path(carpeta) / nombre, f"encuesta/{(rel / nombre).as_posix()}")
        return buf.getvalue()

    def importar_paquete(self, contenido: bytes) -> tuple[str, bool]:
        """Importa un paquete de :meth:`exportar_paquete`. Devuelve (id, si ya existía y se ha importado
        como copia aparte)."""
        with zipfile.ZipFile(io.BytesIO(contenido)) as z:
            info = json.loads(z.read("paquete.json").decode("utf-8"))
            id_ = slug(info["id"])
            copia = self.existe(id_)
            if copia:
                id_ = self.id_libre(f"{info['id']}-importada")
            destino = self.ruta(id_)
            for nombre in z.namelist():
                if not nombre.startswith("encuesta/") or nombre.endswith("/"):
                    continue
                rel = Path(nombre[len("encuesta/"):])
                if rel.is_absolute() or ".." in rel.parts:  # paquete manipulado: se ignora
                    continue
                ruta = destino / rel
                ruta.parent.mkdir(parents=True, exist_ok=True)
                ruta.write_bytes(z.read(nombre))
        if copia:
            enc = self.cargar(id_)
            enc.id = id_
            enc.subtitulo = (enc.subtitulo + " (importada)").strip()
            self.guardar(enc)
        return id_, copia

    # ------------------------------------------------------------------ uso a la vez desde dos ordenadores
    def marcar_en_uso(self, id_: str) -> list[str]:
        """Apunta que este ordenador está usando la encuesta y devuelve qué otros ordenadores la han usado
        en los últimos 10 minutos (para avisar si se trabaja a la vez desde dos sitios con una carpeta
        compartida). Cada ordenador escribe solo su propio archivo, para no pisarse al sincronizar."""
        carpeta = self.ruta(id_) / "en_uso"
        equipo = slug(socket.gethostname()) or "equipo"
        ahora = datetime.now()
        propio = carpeta / f"{equipo}.json"
        try:
            hora = datetime.fromisoformat(_leer_json(propio, {}).get("hora", ""))
        except (ValueError, AttributeError):
            hora = None
        if hora is None or (ahora - hora).total_seconds() > 60:
            try:
                _escribir_json(propio, {"equipo": socket.gethostname(), "hora": ahora.isoformat(timespec="seconds")})
            except OSError:
                pass
        otros = []
        for ruta in carpeta.glob("*.json") if carpeta.exists() else []:
            if ruta == propio:
                continue
            datos = _leer_json(ruta, {}) or {}
            try:
                if (ahora - datetime.fromisoformat(datos.get("hora", ""))).total_seconds() < 600:
                    otros.append(datos.get("equipo") or ruta.stem)
            except ValueError:
                continue
        return otros

    def guardar_logo(self, id_: str, nombre: str, contenido: bytes) -> str:
        nombre = slug(Path(nombre).stem) + Path(nombre).suffix.lower()
        (self.recursos(id_) / nombre).write_bytes(contenido)
        return nombre

    # ------------------------------------------------------------------ maquetas (versiones impresas)
    def maqueta_actual(self, id_: str) -> Maqueta:
        """Maqueta de la versión actual; se guarda para poder leer siempre sus hojas."""
        m = maquetar(self.cargar(id_), self.recursos(id_))
        ruta = self.ruta(id_) / "maquetas" / f"{m.huella}.json"
        if not ruta.exists():
            m.guardar(ruta)
        return m

    def maqueta(self, id_: str, huella: str) -> Maqueta | None:
        ruta = self.ruta(id_) / "maquetas" / f"{huella}.json"
        return Maqueta.cargar(ruta) if ruta.exists() else None

    def huellas(self, id_: str) -> list[str]:
        carpeta = self.ruta(id_) / "maquetas"
        if not carpeta.exists():
            return []
        return [p.stem for p in sorted(carpeta.glob("*.json"), key=lambda p: p.stat().st_mtime)]

    def buscar_maqueta(self, huella: str) -> tuple[str, Maqueta] | None:
        """Busca una versión impresa en todas las encuestas."""
        for id_ in self.ids():
            m = self.maqueta(id_, huella)
            if m is not None:
                return id_, m
        return None

    # ------------------------------------------------------------------ impresiones
    def impresiones(self, id_: str) -> list[dict]:
        return _leer_json(self.ruta(id_) / "impresiones.json", [])

    def siguiente_hoja(self, id_: str) -> int:
        usadas = [i["hasta"] for i in self.impresiones(id_) if i.get("hasta")]
        return max(usadas, default=0) + 1

    def registrar_impresion(self, id_: str, huella: str, desde: int, hasta: int, archivo: str) -> None:
        lista = self.impresiones(id_)
        lista.append({"fecha": datetime.now().isoformat(timespec="seconds"), "huella": huella,
                      "desde": desde, "hasta": hasta, "archivo": archivo})
        _escribir_json(self.ruta(id_) / "impresiones.json", lista)

    # ------------------------------------------------------------------ lotes de escaneos
    def dir_lotes(self, id_: str) -> Path:
        return self.ruta(id_) / "lotes"

    def ruta_lote(self, id_: str, lote: str) -> Path:
        return self.dir_lotes(id_) / lote

    def lotes(self, id_: str) -> list[dict]:
        carpeta = self.dir_lotes(id_)
        if not carpeta.exists():
            return []
        res = []
        for p in sorted(carpeta.iterdir()):
            meta = _leer_json(p / "lote.json", None)
            if meta:
                res.append(meta)
        return res

    def crear_lote(self, id_: str, archivos: list[tuple[str, bytes]]) -> str:
        existentes = [m["id"] for m in self.lotes(id_)]
        papelera = self.raiz / "papelera"  # los números de los lotes borrados no se reutilizan
        if papelera.exists():
            existentes += [p.name.split("_lote-")[1].split("_")[0] for p in papelera.glob(f"{id_}_lote-*")]
        n = 1 + max((int(x[1:]) for x in existentes if x[1:].isdigit()), default=0)
        lote = f"L{n:03d}"
        base = self.ruta_lote(id_, lote)
        (base / "originales").mkdir(parents=True, exist_ok=True)
        nombres = []
        for nombre, contenido in archivos:
            nombre_seguro = Path(nombre).name
            (base / "originales" / nombre_seguro).write_bytes(contenido)
            nombres.append(nombre_seguro)
        _escribir_json(base / "lote.json", {"id": lote, "fecha": datetime.now().isoformat(timespec="seconds"),
                                            "archivos": nombres, "paginas": 0, "errores": 0, "procesado": False,
                                            "sha1": [hashlib.sha1(c).hexdigest() for _, c in archivos]})
        return lote

    def lote_con_archivo(self, id_: str, contenido: bytes) -> str | None:
        """Lote en el que ya se subió exactamente este mismo archivo (o None)."""
        buscado = hashlib.sha1(contenido).hexdigest()
        for meta in self.lotes(id_):
            huellas = meta.get("sha1")
            if huellas is None:  # lotes de versiones anteriores
                carpeta = self.ruta_lote(id_, meta["id"]) / "originales"
                huellas = [hashlib.sha1(f.read_bytes()).hexdigest() for f in sorted(carpeta.iterdir())
                           if f.is_file()] if carpeta.exists() else []
            if buscado in huellas:
                return meta["id"]
        return None

    def guardar_lectura(self, id_: str, lote: str, paginas: list[ResultadoPagina]) -> None:
        base = self.ruta_lote(id_, lote)
        _escribir_json(base / "lectura.json", [p.to_dict() for p in paginas])
        meta = _leer_json(base / "lote.json", {})
        meta.update(paginas=len(paginas), errores=sum(1 for p in paginas if p.error),
                    en_blanco=sum(1 for p in paginas if p.en_blanco), procesado=True)
        _escribir_json(base / "lote.json", meta)

    def lectura(self, id_: str, lote: str) -> list[ResultadoPagina]:
        return [ResultadoPagina.from_dict(d) for d in _leer_json(self.ruta_lote(id_, lote) / "lectura.json", [])]

    def borrar_lote(self, id_: str, lote: str) -> Path:
        """Mueve el lote a la papelera (no lo elimina): se puede recuperar copiándolo de vuelta."""
        destino = self.raiz / "papelera" / f"{id_}_lote-{lote}_{datetime.now():%Y%m%d-%H%M%S}"
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(self.ruta_lote(id_, lote)), destino)
        return destino

    # ------------------------------------------------------------------ revisiones e informe
    def revisiones(self, id_: str) -> dict:
        r = _leer_json(self.ruta(id_) / "revisiones.json", {})
        r.setdefault("campos", {})
        r.setdefault("textos", {})
        r.setdefault("descartados", [])
        r.setdefault("contar_aparte", [])  # páginas que no son la misma hoja que otra con su mismo número
        return r

    def guardar_revisiones(self, id_: str, revisiones: dict) -> None:
        _escribir_json(self.ruta(id_) / "revisiones.json", revisiones)

    def textos_informe(self, id_: str) -> dict:
        return _leer_json(self.ruta(id_) / "informe.json", {})

    def guardar_textos_informe(self, id_: str, textos: dict) -> None:
        _escribir_json(self.ruta(id_) / "informe.json", textos)
