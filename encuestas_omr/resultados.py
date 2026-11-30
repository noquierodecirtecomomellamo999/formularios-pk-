"""Consolidación: junta las páginas leídas en cuestionarios y aplica las revisiones manuales.

- Si las copias se imprimieron numeradas, las páginas se juntan por número de
  cuestionario (da igual el orden de escaneo).
- Si se fotocopió un máster sin numerar, se juntan por orden dentro de cada lote:
  una página 1 empieza un cuestionario nuevo.
- Si varias hojas distintas llevan el mismo número (se fotocopió una hoja numerada o se
  volvió a imprimir el mismo PDF), cada una cuenta como un cuestionario distinto. Solo
  se cuenta una vez una hoja cuando es la misma hoja de papel escaneada dos veces: se
  reconoce porque las marcas son idénticas (cada persona hace las cruces a su manera).
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .almacen import Almacen
from .lector import TINTA_MARCA, TINTA_VACIA, ResultadoCampo, ResultadoPagina, trazo_a_matriz
from .modelo import Encuesta


@dataclass
class RefPagina:
    lote: str
    posicion: int  # posición dentro del lote (0, 1, ...)
    resultado: ResultadoPagina
    hoja: int | None = None  # número de cuestionario (puede venir deducido de las páginas vecinas)

    @property
    def clave(self) -> str:
        """Identifica la página escaneada: lote y posición ("L002-5")."""
        return f"{self.lote}-{self.posicion + 1}"


@dataclass
class Cuestionario:
    id: str
    hoja: int | None
    huella: str
    total_paginas: int
    paginas: dict[int, RefPagina] = field(default_factory=dict)
    numero_repetido: bool = False  # hay otra hoja distinta con el mismo número impreso

    @property
    def faltan(self) -> list[int]:
        return [i for i in range(self.total_paginas) if i not in self.paginas]

    @property
    def nombre(self) -> str:
        if not self.hoja:
            return self.id
        if self.numero_repetido:
            primera = min(self.paginas.values(), key=lambda r: (r.lote, r.posicion))
            return f"nº {self.hoja} (hoja {primera.clave})"
        return f"nº {self.hoja}"


@dataclass
class Aviso:
    """Algo que conviene saber al revisar, con las páginas a las que se refiere (para enseñarlas)."""

    texto: str
    tipo: str = ""  # "repetida" | "numero_repetido" | "faltan"
    paginas: list[RefPagina] = field(default_factory=list)
    clave: str = ""  # "repetida": página que se puede contar aparte si no es la misma hoja


@dataclass
class Respuesta:
    pregunta: str
    tipo: str
    valor: Any = None
    estado: str = "ok"  # ok | dudoso | revisado | sin_datos
    motivo: str = ""
    escrito: bool = False  # abiertas: hay algo escrito
    texto: str = ""  # abiertas: transcripción
    especifique: dict = field(default_factory=dict)  # opción -> {"escrito": bool, "texto": str}


@dataclass
class ItemRevision:
    """Una casilla dudosa (o un texto escrito) que conviene comprobar a mano."""

    cuestionario: str
    pregunta: str
    clave: str  # clave del campo, o "texto:<opcion>" para textos
    ref: RefPagina
    campo: ResultadoCampo | None = None
    opcion: int | None = None
    tipo_texto: str = ""


@dataclass
class Consolidado:
    cuestionarios: list[Cuestionario]
    respuestas: dict[str, dict[str, Respuesta]]
    errores: list[RefPagina]
    avisos: list[Aviso]
    dudas: list[ItemRevision]
    textos: list[ItemRevision]
    descartados: list[str]
    en_blanco: list[RefPagina] = field(default_factory=list)
    fuera_de_grupo: list[str] = field(default_factory=list)  # al ver solo un grupo (ver grupos.py)
    grupo: str = ""  # descripción del grupo que se está viendo ("" = todas las personas)

    @property
    def validos(self) -> list[Cuestionario]:
        return [c for c in self.cuestionarios if c.id not in self.descartados and c.id not in self.fuera_de_grupo]

    @property
    def n_descartados(self) -> int:
        return len({c.id for c in self.cuestionarios} & set(self.descartados))

    @property
    def dudas_pendientes(self) -> list[ItemRevision]:
        return [d for d in self.dudas if self.respuestas[d.cuestionario][d.pregunta].estado == "dudoso"
                and d.cuestionario not in self.descartados]


def clave_revision(cuestionario: str, clave: str) -> str:
    return f"{cuestionario}/{clave}"


def clave_texto(cuestionario: str, pregunta: str, opcion: int | None) -> str:
    return f"{cuestionario}/{pregunta}/{'' if opcion is None else opcion}"


# --------------------------------------------------------------------------- agrupación
def _paginas(almacen: Almacen, encuesta_id: str) -> list[RefPagina]:
    refs = []
    for meta in almacen.lotes(encuesta_id):
        for pos, res in enumerate(almacen.lectura(encuesta_id, meta["id"])):
            refs.append(RefPagina(meta["id"], pos, res, res.hoja if res.qr else None))
    return refs


def _deducir_hojas(refs: list[RefPagina]) -> None:
    """Una página sin QR legible hereda el número de la anterior o siguiente del mismo lote si encaja."""
    for k, r in enumerate(refs):
        if r.resultado.error or r.hoja is not None or r.resultado.indice is None:
            continue
        for vecino, salto in ((k - 1, 1), (k + 1, -1)):
            if 0 <= vecino < len(refs):
                v = refs[vecino]
                if (v.lote == r.lote and v.hoja and not v.resultado.error and v.resultado.huella == r.resultado.huella
                        and v.resultado.indice is not None and v.resultado.indice + salto == r.resultado.indice):
                    r.hoja = v.hoja
                    break


def _correlacion(a: str, b: str) -> float:
    x, y = trazo_a_matriz(a), trazo_a_matriz(b)
    x, y = x - x.mean(), y - y.mean()
    d = float(np.sqrt((x * x).sum() * (y * y).sum()))
    return float((x * y).sum()) / d if d > 0 else 1.0


def misma_hoja(a: ResultadoPagina, b: ResultadoPagina) -> bool:
    """¿Son dos escaneos de la misma hoja de papel (y no dos hojas distintas con el mismo número)?

    Dos personas pueden dar las mismas respuestas, pero no hacen las cruces igual: se comparan
    las miniaturas de las marcas. Con lecturas antiguas, sin miniaturas, se compara la cantidad de
    tinta de cada casilla, con más cautela.
    """
    if a.huella != b.huella or a.indice != b.indice:
        return False
    ca, cb = {c.clave: c for c in a.campos}, {c.clave: c for c in b.campos}
    if ca.keys() != cb.keys():
        return False
    correlaciones, diferencias = [], []
    for clave, x in ca.items():
        y = cb[clave]
        if x.estado == "ok" and y.estado == "ok" and sorted(x.seleccion) != sorted(y.seleccion):
            return False
        for i, (t1, t2) in enumerate(zip(x.tinta, y.tinta)):
            if max(t1, t2) < TINTA_VACIA:
                continue
            if abs(t1 - t2) > TINTA_MARCA:  # una casilla marcada en una y vacía en la otra
                return False
            diferencias.append(abs(t1 - t2))
            if i < len(x.trazos) and i < len(y.trazos) and x.trazos[i] and y.trazos[i]:
                correlaciones.append(_correlacion(x.trazos[i], y.trazos[i]))
    ta = {(t.pregunta, t.opcion): t for t in a.textos}
    tb = {(t.pregunta, t.opcion): t for t in b.textos}
    escritos = 0
    for clave, x in ta.items():
        y = tb.get(clave)
        if y is None or x.escrito != y.escrito:
            return False
        if x.escrito:
            escritos += 1
            if not 0.7 <= (x.tinta + 1) / (y.tinta + 1) <= 1.43:
                return False
    if correlaciones:
        return statistics.median(correlaciones) >= 0.93 and min(correlaciones) >= 0.75
    if not diferencias:
        return True  # sin marcas ni escritura en ninguna de las dos: no hay nada que las distinga
    return len(diferencias) >= 3 and max(diferencias) <= 0.05 and statistics.fmean(diferencias) <= 0.02


@dataclass
class _Tanda:
    """Páginas seguidas de un mismo número de cuestionario dentro de un lote (una hoja de papel)."""

    hoja: int
    huella: str
    paginas: dict[int, RefPagina] = field(default_factory=dict)

    @property
    def primera(self) -> RefPagina:
        return min(self.paginas.values(), key=lambda r: r.posicion)


def agrupar(almacen: Almacen, encuesta_id: str, contar_aparte: set[str] | frozenset = frozenset()
            ) -> tuple[list[Cuestionario], list[RefPagina], list[Aviso], list[RefPagina]]:
    """Junta las páginas en cuestionarios. Devuelve (cuestionarios, páginas sin leer, avisos, páginas en blanco).

    ``contar_aparte``: páginas que el usuario ha indicado que no son la misma hoja que otra con el
    mismo número (aunque lo parezcan)."""
    refs = _paginas(almacen, encuesta_id)
    _deducir_hojas(refs)
    errores = [r for r in refs if r.resultado.error]
    en_blanco = [r for r in refs if r.resultado.en_blanco]
    avisos: list[Aviso] = []
    total_paginas: dict[str, int] = {}

    def paginas_de(huella: str) -> int:
        if huella not in total_paginas:
            m = almacen.maqueta(encuesta_id, huella)
            total_paginas[huella] = len(m.paginas) if m else 1
        return total_paginas[huella]

    # 1) Recorrido en el orden de escaneo: tandas numeradas y cuestionarios sin numerar
    elementos: list[Cuestionario | _Tanda] = []
    tanda_actual: dict[tuple[str, int], _Tanda] = {}
    actual: Cuestionario | None = None
    contador: dict[str, int] = defaultdict(int)
    for r in refs:
        res, indice = r.resultado, r.resultado.indice
        if res.error or res.en_blanco or indice is None:
            continue
        if r.hoja:
            t = tanda_actual.get((r.lote, r.hoja))
            # Una página que ya está en la tanda empieza otra hoja con el mismo número
            if t is None or indice in t.paginas or t.huella != res.huella:
                t = _Tanda(r.hoja, res.huella)
                tanda_actual[(r.lote, r.hoja)] = t
                elementos.append(t)
            t.paginas[indice] = r
            continue
        # Sin numerar: por orden dentro del lote
        nuevo = (actual is None or actual.paginas.get(min(actual.paginas)).lote != r.lote
                 or actual.huella != res.huella or indice in actual.paginas or indice < max(actual.paginas))
        if nuevo:
            contador[r.lote] += 1
            actual = Cuestionario(f"{r.lote}-{contador[r.lote]:03d}", None, res.huella, paginas_de(res.huella))
            elementos.append(actual)
        actual.paginas[indice] = r

    # 2) Las tandas con el mismo número se juntan si son la misma hoja escaneada otra vez o si
    #    completan las páginas que le faltaban a un cuestionario; si no, son otro cuestionario.
    orden: list[Cuestionario] = []
    por_numero: dict[int, list[Cuestionario]] = defaultdict(list)
    for el in elementos:
        if isinstance(el, Cuestionario):
            orden.append(el)
            continue
        t = el
        candidatos = [c for c in por_numero[t.hoja] if c.huella == t.huella]
        destino = None
        if t.primera.clave not in contar_aparte:
            for c in candidatos:
                comunes = t.paginas.keys() & c.paginas.keys()
                if comunes and all(misma_hoja(t.paginas[i].resultado, c.paginas[i].resultado) for i in comunes):
                    destino = c
                    break
        if destino is None:
            destino = next((c for c in candidatos if not t.paginas.keys() & c.paginas.keys()), None)
        if destino is None:
            otros = por_numero[t.hoja]
            cid = f"N{t.hoja:04d}" if not otros else f"N{t.hoja:04d}-{t.primera.clave}"
            destino = Cuestionario(cid, t.hoja, t.huella, paginas_de(t.huella), numero_repetido=bool(otros))
            if otros:
                otros[0].numero_repetido = True
            otros.append(destino)
            orden.append(destino)
        repetidas = []
        for indice, r in sorted(t.paginas.items()):
            ya = destino.paginas.get(indice)
            if ya is None:
                destino.paginas[indice] = r
            else:
                repetidas.append((indice, ya, r))
        if repetidas:
            _, ya, r = repetidas[0]
            numeros = ", ".join(str(i + 1) for i, _, _ in repetidas)
            una = len(repetidas) == 1
            avisos.append(Aviso(
                f"{'La página' if una else 'Las páginas'} {numeros} del cuestionario {destino.nombre} "
                f"{'está escaneada' if una else 'están escaneadas'} dos veces ({ya.resultado.origen} y "
                f"{r.resultado.origen}{'' if una else '…'}): es la misma hoja de papel y se cuenta una sola vez.",
                "repetida", [ya, r], t.primera.clave))

    for numero, lista in sorted(por_numero.items()):
        if len(lista) > 1:
            avisos.append(Aviso(
                f"El número {numero} aparece en {len(lista)} hojas distintas (¿se fotocopió una hoja numerada o "
                f"se imprimió dos veces el mismo PDF?). Cada hoja se cuenta como un cuestionario distinto.",
                "numero_repetido", [min(c.paginas.values(), key=lambda r: (r.lote, r.posicion)) for c in lista]))
    for c in orden:
        if c.faltan:
            avisos.append(Aviso(f"Al cuestionario {c.nombre} le faltan páginas: "
                                f"{', '.join(str(i + 1) for i in c.faltan)}.", "faltan",
                                [c.paginas[i] for i in sorted(c.paginas)]))
    return orden, errores, avisos, en_blanco


# --------------------------------------------------------------------------- respuestas
def _seleccion(cid: str, campo: ResultadoCampo, revisiones: dict) -> tuple[list[int], str, str]:
    k = clave_revision(cid, campo.clave)
    if k in revisiones["campos"]:
        return list(revisiones["campos"][k]), "revisado", ""
    return list(campo.seleccion), campo.estado, campo.motivo


def _peor(estados: list[str]) -> str:
    for e in ("dudoso", "revisado", "ok"):
        if e in estados:
            return e
    return "ok"


def construir_respuestas(enc: Encuesta, c: Cuestionario, revisiones: dict, preguntas_pagina: dict[int, set[str]]
                         ) -> dict[str, Respuesta]:
    campos: dict[str, list[ResultadoCampo]] = defaultdict(list)
    textos: dict[str, list] = defaultdict(list)
    for ref in c.paginas.values():
        for campo in ref.resultado.campos:
            campos[campo.pregunta].append(campo)
        for t in ref.resultado.textos:
            textos[t.pregunta].append(t)
    presentes = set()
    for indice in c.paginas:
        presentes |= preguntas_pagina.get(indice, set())

    salida: dict[str, Respuesta] = {}
    for e in enc.preguntas:
        r = Respuesta(e.id, e.tipo)
        salida[e.id] = r
        if e.id not in presentes:
            r.estado = "sin_datos"
            continue
        lista = sorted(campos.get(e.id, []), key=lambda x: (x.fila if x.fila is not None else -1))
        selecciones = [(x, *_seleccion(c.id, x, revisiones)) for x in lista]
        r.estado = _peor([s[2] for s in selecciones]) if selecciones else "ok"
        r.motivo = "; ".join(sorted({s[3] for s in selecciones if s[3]}))
        if e.tipo == "unica":
            sel = selecciones[0][1] if selecciones else []
            r.valor = sel[0] if len(sel) == 1 else None
        elif e.tipo == "multiple":
            r.valor = sorted(selecciones[0][1]) if selecciones else []
        elif e.tipo == "escala":
            r.valor = {x.fila: (sel[0] if len(sel) == 1 else None) for x, sel, _, _ in selecciones}
        elif e.tipo == "numero":
            cifras = [sel for _, sel, _, _ in selecciones]
            r.valor = _numero(cifras)
            if r.valor is None and any(cifras) and r.estado == "ok":
                r.estado, r.motivo = "dudoso", "número incompleto"
        elif e.tipo == "abierta":
            ts = [t for t in textos.get(e.id, []) if t.tipo == "texto_libre"]
            r.escrito = any(t.escrito for t in ts)
            r.texto = revisiones["textos"].get(clave_texto(c.id, e.id, None), "")
            r.valor = r.texto or None
            r.estado = "ok"
        for t in textos.get(e.id, []):
            if t.tipo == "especifique":
                r.especifique[t.opcion] = {
                    "escrito": t.escrito, "texto": revisiones["textos"].get(clave_texto(c.id, e.id, t.opcion), "")}
    return salida


def _numero(cifras: list[list[int]]) -> int | None:
    """[[], [7], [2]] -> 72. Las cifras en blanco solo se admiten a la izquierda."""
    digitos = []
    empezado = False
    for sel in cifras:
        if not sel:
            if empezado:
                return None
            continue
        if len(sel) > 1:
            return None
        empezado = True
        digitos.append(str(sel[0]))
    return int("".join(digitos)) if digitos else None


def consolidar(almacen: Almacen, encuesta_id: str, enc: Encuesta | None = None) -> Consolidado:
    enc = enc or almacen.cargar(encuesta_id)
    revisiones = almacen.revisiones(encuesta_id)
    cuestionarios, errores, avisos, en_blanco = agrupar(almacen, encuesta_id, set(revisiones["contar_aparte"]))
    maquetas: dict[str, dict[int, set[str]]] = {}
    respuestas: dict[str, dict[str, Respuesta]] = {}
    dudas: list[ItemRevision] = []
    textos: list[ItemRevision] = []
    for c in cuestionarios:
        if c.huella not in maquetas:
            m = almacen.maqueta(encuesta_id, c.huella)
            mapa: dict[int, set[str]] = {}
            if m:
                for p in m.paginas:
                    mapa[p.indice] = {x["pregunta"] for x in p.campos} | {z["pregunta"] for z in p.zonas}
            maquetas[c.huella] = mapa
        respuestas[c.id] = construir_respuestas(enc, c, revisiones, maquetas[c.huella])
        for indice, ref in sorted(c.paginas.items()):
            for campo in ref.resultado.campos:
                if campo.estado == "dudoso" or clave_revision(c.id, campo.clave) in revisiones["campos"]:
                    dudas.append(ItemRevision(c.id, campo.pregunta, campo.clave, ref, campo))
            for t in ref.resultado.textos:
                if t.escrito:
                    textos.append(ItemRevision(c.id, t.pregunta, f"texto:{t.opcion}", ref, opcion=t.opcion,
                                               tipo_texto=t.tipo))
    return Consolidado(cuestionarios, respuestas, errores, avisos, dudas, textos, list(revisiones["descartados"]),
                       en_blanco)
