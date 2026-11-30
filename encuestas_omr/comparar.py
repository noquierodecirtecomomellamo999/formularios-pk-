"""Comparación con otra encuesta: el año anterior, u otro programa con las mismas preguntas.

Las preguntas se emparejan por su texto (y sus opciones), así que vale también para encuestas que no
se han duplicado una de otra, siempre que las preguntas sean las mismas.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from .analisis import POCAS_RESPUESTAS, ResumenPregunta, num, pct
from .modelo import Encuesta

PARECIDO_MINIMO = 0.8


def _normal(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()
    t = re.sub(r"^\s*(\d+[.)]?)+\s*", "", t)  # sin la numeración
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _parecido(a: str, b: str) -> float:
    a, b = _normal(a), _normal(b)
    return 1.0 if a == b else SequenceMatcher(None, a, b).ratio()


def _listas_parecidas(a: list[str], b: list[str]) -> bool:
    return len(a) == len(b) and all(_parecido(x, y) >= PARECIDO_MINIMO for x, y in zip(a, b))


def emparejar(enc: Encuesta, otra: Encuesta) -> dict[str, str]:
    """{id de la pregunta en ``enc``: id de la misma pregunta en ``otra``}."""
    res: dict[str, str] = {}
    usadas: set[str] = set()
    for e in enc.preguntas:
        mejor, nota = None, 0.0
        for f in otra.preguntas:
            if f.id in usadas or f.tipo != e.tipo:
                continue
            if e.tipo in ("unica", "multiple") and not _listas_parecidas(e.opciones, f.opciones):
                continue
            if e.tipo == "escala" and [_normal(v) for v in e.valores] != [_normal(v) for v in f.valores]:
                continue
            p = _parecido(e.texto, f.texto) + (0.05 if e.id == f.id else 0)
            if p > nota:
                mejor, nota = f, p
        if mejor is not None and nota >= PARECIDO_MINIMO:
            res[e.id] = mejor.id
            usadas.add(mejor.id)
    return res


@dataclass
class Comparacion:
    filas: list[tuple[str, str, str, str]] = field(default_factory=list)  # (qué, ahora, antes, diferencia)
    frase: str = ""
    resumen: list[tuple[str, str, str, str]] = field(default_factory=list)  # filas para la tabla de evolución


def _dif_puntos(ahora: float, antes: float) -> str:
    d = round(ahora - antes, 1)
    if d == 0:
        return "igual"
    return f"{'+' if d > 0 else '−'}{num(abs(d), 1)} puntos"


def _dif_media(ahora: float, antes: float) -> str:
    d = round(ahora - antes, 2)
    if d == 0:
        return "igual"
    return f"{'+' if d > 0 else '−'}{num(abs(d))}"


def _con_n(p: float | None, n: int) -> str:
    return f"{pct(p)} (n = {n})" if p is not None else "–"


def _cautela(*ns: int) -> str:
    if any(0 < n < POCAS_RESPUESTAS for n in ns):
        return " Con tan pocas respuestas, la diferencia puede deberse al azar."
    return ""


def comparar_pregunta(r: ResumenPregunta, o: ResumenPregunta, nombre_otra: str) -> Comparacion | None:
    e = r.elemento
    c = Comparacion()
    if e.tipo in ("unica", "multiple"):
        if not r.n_validas or not o.n_validas:
            return None
        if e.tipo == "unica" and e.favorables:
            fav = [k for k in e.favorables if k < len(r.tabla) and k < len(o.tabla)]
            ahora = 100 * sum(r.tabla[k].n for k in fav) / r.n_validas
            antes = 100 * sum(o.tabla[k].n for k in fav) / o.n_validas
            nombres = " o ".join(f"«{r.tabla[k].nombre}»" for k in fav)
            fila = (nombres, _con_n(ahora, r.n_validas), _con_n(antes, o.n_validas), _dif_puntos(ahora, antes))
            c.filas.append(fila)
            c.resumen.append(fila)
            if round(ahora, 1) == round(antes, 1):
                c.frase = f"Respecto a «{nombre_otra}», {nombres} se mantiene en el {pct(ahora)}."
            else:
                verbo = "sube" if ahora > antes else "baja"
                c.frase = (f"Respecto a «{nombre_otra}», {nombres} {verbo} del {pct(antes)} al {pct(ahora)} "
                           f"({_dif_puntos(ahora, antes)}).")
        for k, f in enumerate(r.tabla):
            if k < len(o.tabla):
                c.filas.append((f"«{f.nombre}»", pct(f.pct), pct(o.tabla[k].pct),
                                _dif_puntos(f.pct, o.tabla[k].pct) if f.pct is not None and o.tabla[k].pct is not None
                                else ""))
        if not c.frase:
            mayor = max(range(min(len(r.tabla), len(o.tabla))),
                        key=lambda k: abs((r.tabla[k].pct or 0) - (o.tabla[k].pct or 0)))
            f, g = r.tabla[mayor], o.tabla[mayor]
            fila = (f"«{f.nombre}»", _con_n(f.pct, r.n_validas), _con_n(g.pct, o.n_validas),
                    _dif_puntos(f.pct or 0, g.pct or 0))
            c.resumen.append(fila)
            c.frase = (f"Respecto a «{nombre_otra}», el mayor cambio es en «{f.nombre}»: del {pct(g.pct)} al "
                       f"{pct(f.pct)} ({_dif_puntos(f.pct or 0, g.pct or 0)}).")
        c.frase += _cautela(r.n_validas, o.n_validas)
        return c
    if e.tipo == "escala":
        cambios = []
        for fr in r.filas:
            fo = max(o.filas, key=lambda x: _parecido(x.etiqueta, fr.etiqueta), default=None)
            if fo is None or _parecido(fo.etiqueta, fr.etiqueta) < PARECIDO_MINIMO:
                continue
            if fr.media is None or fo.media is None:
                continue
            fila = (fr.etiqueta, f"{num(fr.media)} (n = {fr.n})", f"{num(fo.media)} (n = {fo.n})",
                    _dif_media(fr.media, fo.media))
            c.filas.append(fila)
            c.resumen.append((f"{fr.etiqueta} (media)" if len(r.filas) > 1 else "Media", *fila[1:]))
            cambios.append((fr.media - fo.media, fr, fo))
        if not cambios:
            return None
        sube = max(cambios, key=lambda x: x[0])
        baja = min(cambios, key=lambda x: x[0])
        if len(cambios) == 1:
            d, fr, fo = cambios[0]
            c.frase = (f"Respecto a «{nombre_otra}», la media pasa de {num(fo.media)} a {num(fr.media)} "
                       f"({_dif_media(fr.media, fo.media)}).")
        else:
            suben = sum(1 for d, _, _ in cambios if d > 0)
            c.frase = f"Respecto a «{nombre_otra}», suben {suben} de {len(cambios)} aspectos."
            if sube[0] > 0:
                c.frase += f" Lo que más sube: «{sube[1].etiqueta}» ({_dif_media(sube[1].media, sube[2].media)})."
            if baja[0] < 0:
                c.frase += f" Lo que más baja: «{baja[1].etiqueta}» ({_dif_media(baja[1].media, baja[2].media)})."
        c.frase += _cautela(*(x[1].n for x in cambios), *(x[2].n for x in cambios))
        return c
    if e.tipo == "numero" and r.numeros and o.numeros:
        ahora, antes = sum(r.numeros) / len(r.numeros), sum(o.numeros) / len(o.numeros)
        fila = ("Media", f"{num(ahora, 1)} (n = {len(r.numeros)})", f"{num(antes, 1)} (n = {len(o.numeros)})",
                _dif_media(ahora, antes))
        c.filas.append(fila)
        c.resumen.append(fila)
        c.frase = f"Respecto a «{nombre_otra}», la media pasa de {num(antes, 1)} a {num(ahora, 1)}."
        return c
    return None


def comparar(enc: Encuesta, resumenes: list[ResumenPregunta], otra: Encuesta,
             resumenes_otra: list[ResumenPregunta], nombre_otra: str) -> dict[str, Comparacion]:
    pares = emparejar(enc, otra)
    por_id_otra = {r.elemento.id: r for r in resumenes_otra}
    res = {}
    for r in resumenes:
        if r.elemento.id in pares:
            c = comparar_pregunta(r, por_id_otra[pares[r.elemento.id]], nombre_otra)
            if c:
                res[r.elemento.id] = c
    return res


def nombre_encuesta(enc: Encuesta) -> str:
    return f"{enc.titulo} · {enc.subtitulo}" if enc.subtitulo else enc.titulo


def nombre_corto(enc: Encuesta, otra: Encuesta) -> str:
    """Lo que distingue a la otra encuesta, para las tablas: «Año 2025» en vez del título completo."""
    if _normal(otra.titulo) != _normal(enc.titulo):
        return nombre_encuesta(otra)
    partes_actual = {_normal(x) for x in re.split(r"[·,|–-]", enc.subtitulo or "")}
    propias = [x.strip() for x in re.split(r"[·,|–-]", otra.subtitulo or "") if x.strip()
               and _normal(x) not in partes_actual]
    return " · ".join(propias) or otra.subtitulo or otra.titulo
