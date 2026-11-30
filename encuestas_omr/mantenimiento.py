"""Copias de seguridad automáticas de la carpeta de datos y aviso de versiones nuevas."""

from __future__ import annotations

import json
import os
import urllib.request
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from . import __version__

CARPETA_COPIAS = "copias_de_seguridad"
COPIAS_A_CONSERVAR = 3
DIAS_ENTRE_COPIAS = 7
_NO_COPIAR = {CARPETA_COPIAS, "papelera", "cache_omr", "en_uso"}

REPOSITORIO = "noquierodecirtecomomellamo999/formularios-pk-"
URL_DESCARGA = f"https://github.com/{REPOSITORIO}/releases/latest/download/Instalar-Encuestas-CIRENC.exe"


# --------------------------------------------------------------------------- copias de seguridad
def _archivos(raiz: Path):
    for carpeta, subcarpetas, archivos in os.walk(raiz):
        subcarpetas[:] = [d for d in subcarpetas if d not in _NO_COPIAR]
        for nombre in archivos:
            if not nombre.endswith(".tmp"):
                yield Path(carpeta) / nombre


def copias(raiz: Path) -> list[Path]:
    """Copias existentes, de la más antigua a la más reciente."""
    carpeta = Path(raiz) / CARPETA_COPIAS
    return sorted(carpeta.glob("datos_*.zip"), key=lambda r: (r.stat().st_mtime, r.name)) if carpeta.exists() else []


def hacer_copia(raiz: Path, conservar: int = COPIAS_A_CONSERVAR) -> Path:
    """Guarda toda la carpeta de datos en un .zip dentro de «copias_de_seguridad» y borra las más antiguas."""
    raiz = Path(raiz)
    base = f"datos_{datetime.now():%Y-%m-%d_%H%M%S}"
    destino = raiz / CARPETA_COPIAS / f"{base}.zip"
    n = 2
    while destino.exists():  # dos copias en el mismo segundo
        destino, n = raiz / CARPETA_COPIAS / f"{base}-{n}.zip", n + 1
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_suffix(".zip.tmp")
    with zipfile.ZipFile(temporal, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for ruta in _archivos(raiz):
            try:
                z.write(ruta, ruta.relative_to(raiz).as_posix())
            except OSError:  # archivo abierto o borrado mientras tanto: se sigue con los demás
                continue
    os.replace(temporal, destino)
    for vieja in copias(raiz)[:-conservar]:
        vieja.unlink(missing_ok=True)
    return destino


def ultimo_cambio(raiz: Path) -> datetime | None:
    fechas = [r.stat().st_mtime for r in _archivos(Path(raiz))]
    return datetime.fromtimestamp(max(fechas)) if fechas else None


def copia_necesaria(raiz: Path, dias: int = DIAS_ENTRE_COPIAS) -> bool:
    """Toca hacer copia si la última tiene más de ``dias`` días y desde entonces ha cambiado algo."""
    hechas = copias(raiz)
    cambio = ultimo_cambio(raiz)
    if cambio is None:
        return False
    if not hechas:
        return True
    ultima = datetime.fromtimestamp(hechas[-1].stat().st_mtime)
    return datetime.now() - ultima > timedelta(days=dias) and cambio > ultima


# --------------------------------------------------------------------------- versiones
def _numeros(version: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in version.lstrip("vV").split("."))
    except ValueError:
        return (0,)


def es_mas_nueva(version: str, actual: str = __version__) -> bool:
    return _numeros(version) > _numeros(actual)


def version_publicada(timeout: float = 4.0) -> str | None:
    """Última versión publicada en GitHub (None si no hay internet o no se puede saber)."""
    try:
        peticion = urllib.request.Request(f"https://api.github.com/repos/{REPOSITORIO}/releases/latest",
                                          headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "Encuestas-CIRENC"})
        with urllib.request.urlopen(peticion, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8")).get("tag_name", "").lstrip("vV") or None
    except Exception:
        return None
