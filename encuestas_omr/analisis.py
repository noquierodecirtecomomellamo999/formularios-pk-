"""Análisis de resultados: frecuencias, porcentajes, medias y frases de resumen."""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from .modelo import Elemento, Encuesta
from .resultados import Consolidado


# --------------------------------------------------------------------------- formato numérico (es-ES)
def num(x: float, decimales: int = 2) -> str:
    """8.95 -> '8,95'; 9.0 -> '9'."""
    if x is None:
        return "–"
    s = f"{x:.{decimales}f}".rstrip("0").rstrip(".") if decimales else f"{x:.0f}"
    return s.replace(".", ",")


def pct(p: float | None) -> str:
    """Porcentaje con un decimal como máximo: 86.36 -> '86,4 %', 84.0 -> '84 %'."""
    if p is None:
        return "–"
    return f"{num(round(p, 1), 1)} %"


POCAS_RESPUESTAS = 10  # con menos respuestas se avisa de que cada persona pesa mucho en los porcentajes


def _v(n: int, singular: str, plural: str) -> str:
    """Concordancia: _v(1, "responde", "responden")."""
    return singular if n == 1 else plural


def quienes(n: int, verbo: str = "responde", verbo_pl: str = "responden") -> str:
    """'la única persona que responde' / 'las 11 personas que responden'."""
    return f"la única persona que {verbo}" if n == 1 else f"las {n} personas que {verbo_pl}"


def _lista_y(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " o " + items[-1]


# --------------------------------------------------------------------------- estructuras
@dataclass
class Fila:
    etiqueta: str
    n: int
    pct: float | None

    @property
    def nombre(self) -> str:
        """Etiqueta para usar dentro de una frase: sin los dos puntos finales de "Sí, ¿cuál?:"."""
        return self.etiqueta.rstrip(": ").strip()


@dataclass
class ResumenFilaEscala:
    etiqueta: str
    n: int  # respuestas con puntuación
    n_extras: int  # "No usa", "NS/NC"...
    n_blanco: int
    media: float | None
    mediana: float | None
    pct_umbral: float | None
    distribucion: list[Fila]  # una por columna (valores + extras), % sobre respuestas


@dataclass
class ResumenPregunta:
    elemento: Elemento
    n_total: int = 0  # cuestionarios que tienen esta pregunta
    n_validas: int = 0  # han respondido
    n_blanco: int = 0
    n_dudosas: int = 0  # dudas sin revisar incluidas en el recuento
    tabla: list[Fila] = field(default_factory=list)
    filas: list[ResumenFilaEscala] = field(default_factory=list)
    numeros: list[int] = field(default_factory=list)
    textos: list[str] = field(default_factory=list)
    n_escritos: int = 0
    especifique: list[str] = field(default_factory=list)
    n_especifique_sin_transcribir: int = 0
    frase: str = ""
    destacado: str = ""  # frase corta para las conclusiones

    @property
    def umbral(self) -> float | None:
        e = self.elemento
        if e.tipo != "escala":
            return None
        if e.umbral is not None:
            return e.umbral
        p = e.puntuaciones()
        return p[0] + (p[-1] - p[0]) * 0.75 if p else None


# --------------------------------------------------------------------------- cálculo
def resumir(enc: Encuesta, cons: Consolidado) -> list[ResumenPregunta]:
    validos = [c.id for c in cons.validos]
    resumenes = []
    for e in enc.preguntas:
        r = ResumenPregunta(e)
        respuestas = [cons.respuestas[cid][e.id] for cid in validos if e.id in cons.respuestas.get(cid, {})]
        respuestas = [x for x in respuestas if x.estado != "sin_datos"]
        r.n_total = len(respuestas)
        r.n_dudosas = sum(1 for x in respuestas if x.estado == "dudoso")
        if e.tipo == "unica":
            cuenta = [0] * len(e.opciones)
            for x in respuestas:
                if x.valor is not None:
                    cuenta[x.valor] += 1
            r.n_validas = sum(cuenta)
            r.n_blanco = r.n_total - r.n_validas
            r.tabla = [Fila(o, n, 100 * n / r.n_validas if r.n_validas else None) for o, n in zip(e.opciones, cuenta)]
        elif e.tipo == "multiple":
            cuenta = [0] * len(e.opciones)
            for x in respuestas:
                for k in x.valor or []:
                    cuenta[k] += 1
            r.n_validas = sum(1 for x in respuestas if x.valor)
            r.n_blanco = r.n_total - r.n_validas
            r.tabla = [Fila(o, n, 100 * n / r.n_validas if r.n_validas else None) for o, n in zip(e.opciones, cuenta)]
        elif e.tipo == "escala":
            r.filas = _resumir_escala(e, respuestas, r.umbral)
            r.n_validas = max((f.n + f.n_extras for f in r.filas), default=0)
            r.n_blanco = r.n_total - r.n_validas
        elif e.tipo == "numero":
            r.numeros = [x.valor for x in respuestas if x.valor is not None]
            r.n_validas = len(r.numeros)
            r.n_blanco = r.n_total - r.n_validas
        elif e.tipo == "abierta":
            r.n_escritos = sum(1 for x in respuestas if x.escrito or x.texto)
            r.textos = [x.texto for x in respuestas if x.texto]
            r.n_validas = r.n_escritos
        if e.tipo in ("unica", "multiple") and e.con_texto:
            for x in respuestas:
                for _, info in x.especifique.items():
                    if info.get("texto"):
                        r.especifique.append(info["texto"])
                    elif info.get("escrito"):
                        r.n_especifique_sin_transcribir += 1
        r.frase, r.destacado = frase_resultado(r)
        resumenes.append(r)
    return resumenes


def _resumir_escala(e: Elemento, respuestas, umbral) -> list[ResumenFilaEscala]:
    puntos = e.puntuaciones()
    nval = len(e.valores)
    filas = []
    for i, etq in enumerate(e.filas):
        cuenta = [0] * (nval + len(e.extras))
        blanco = 0
        for x in respuestas:
            v = (x.valor or {}).get(i)
            if v is None:
                blanco += 1
            else:
                cuenta[v] += 1
        n = sum(cuenta[:nval])
        n_extras = sum(cuenta[nval:])
        valores = [puntos[k] for k in range(nval) for _ in range(cuenta[k])]
        media = statistics.fmean(valores) if valores else None
        mediana = statistics.median(valores) if valores else None
        p_umbral = 100 * sum(1 for v in valores if v >= umbral) / n if (n and umbral is not None) else None
        total = n + n_extras
        etiquetas = list(e.valores) + list(e.extras)
        dist = [Fila(etiquetas[k], cuenta[k], 100 * cuenta[k] / total if total else None) for k in range(len(etiquetas))]
        filas.append(ResumenFilaEscala(etq or e.texto, n, n_extras, blanco, media, mediana, p_umbral, dist))
    return filas


# --------------------------------------------------------------------------- base de cada dato
def texto_base(r: ResumenPregunta) -> str:
    """Cuántas personas responden y sobre cuántas se calcula cada dato (qué mide cada porcentaje)."""
    e = r.elemento
    total = r.n_total
    if total == 0:
        return "Ningún cuestionario leído incluye esta pregunta."
    if e.tipo in ("unica", "multiple", "numero"):
        if r.n_validas == total:
            txt = f"Responden las {total} personas." if total > 1 else "Responde la única persona encuestada."
        else:
            txt = (f"{_v(r.n_validas, 'Responde', 'Responden')} {r.n_validas} de {total} personas "
                   f"({r.n_blanco} sin respuesta).")
        if e.tipo == "unica" and r.n_validas:
            txt += f" Los porcentajes se calculan sobre {quienes(r.n_validas)}."
        if e.tipo == "multiple" and r.n_validas:
            txt += (f" Los porcentajes se calculan sobre {quienes(r.n_validas)}; como cada persona puede marcar "
                    "varias opciones, no suman 100.")
        return txt
    if e.tipo == "escala":
        p = e.puntuaciones()
        rango = f"Escala de {num(p[0])} a {num(p[-1])}" if p else "Escala"
        extras = " / ".join(f"«{x}»" for x in e.extras)
        if len(r.filas) == 1:
            f = r.filas[0]
            partes = [f"{_v(f.n, 'Puntúa', 'Puntúan')} {f.n} de {total} personas"]
            if f.n_extras:
                partes.append(f"{f.n_extras} {_v(f.n_extras, 'marca', 'marcan')} {extras}")
            if f.n_blanco:
                partes.append(f"{f.n_blanco} sin respuesta")
            if not f.n:
                return ", ".join(partes) + "."
            return (", ".join(partes) + f". {rango}: la media y los porcentajes se calculan sobre "
                    f"{quienes(f.n, 'puntúa', 'puntúan')}.")
        txt = (f"{total} cuestionarios. {rango}. En cada aspecto, la media y los porcentajes se calculan sobre "
               "las personas que lo puntúan (columna «Puntúan»)")
        txt += f"; {extras} y las respuestas en blanco no cuentan." if e.extras else "; las respuestas en blanco no cuentan."
        return txt
    if e.tipo == "abierta":
        return f"{_v(r.n_escritos, 'Escribe', 'Escriben')} algo {r.n_escritos} de {total} personas."
    return ""


def aviso_pocas_global(n_cuestionarios: int) -> str:
    """Advertencia general cuando la encuesta entera tiene pocos cuestionarios (en vez de repetirla en
    cada pregunta)."""
    if not 0 < n_cuestionarios < POCAS_RESPUESTAS:
        return ""
    quien = "solo hay un cuestionario" if n_cuestionarios == 1 else f"solo hay {n_cuestionarios} cuestionarios"
    return (f"Pocas respuestas: {quien}. Cada persona supone un {pct(100 / n_cuestionarios)} o más, así que "
            "los porcentajes pueden cambiar mucho con unas pocas respuestas más. Conviene leerlos con cautela.")


def aviso_pocas(r: ResumenPregunta, n_cuestionarios: int | None = None) -> str:
    """Advertencia cuando hay tan pocas respuestas que cada persona cambia mucho los porcentajes.

    Si se da ``n_cuestionarios`` y la encuesta entera tiene pocos, no se repite en cada pregunta (ya lo dice
    :func:`aviso_pocas_global`)."""
    e = r.elemento
    if e.tipo in ("abierta", "numero"):
        return ""
    if n_cuestionarios is not None and n_cuestionarios < POCAS_RESPUESTAS:
        return ""
    n = max((f.n for f in r.filas), default=0) if e.tipo == "escala" else r.n_validas
    if not 0 < n < POCAS_RESPUESTAS:
        return ""
    quien = "solo responde una persona" if n == 1 else f"solo responden {n} personas"
    return (f"Pocas respuestas: {quien}. Cada persona supone un {pct(100 / n)}, así que los porcentajes "
            "pueden cambiar mucho con unas pocas respuestas más.")


# --------------------------------------------------------------------------- frases
def _cuantas(f: Fila, base: int) -> str:
    """'45,5 %, 5 de 11'."""
    return f"{pct(f.pct)}, {f.n} de {base}"


def frase_resultado(r: ResumenPregunta) -> tuple[str, str]:
    """Frase de "Resultado:" para el informe y frase corta para las conclusiones.

    Las frases dicen siempre sobre cuántas personas se calcula el porcentaje: un «100 %» de 3
    personas no es lo mismo que de 300.
    """
    e = r.elemento
    if r.n_total == 0:
        return "No hay respuestas para esta pregunta.", ""
    if e.tipo in ("unica", "multiple") and r.n_validas == 0:
        return "Nadie ha respondido a esta pregunta.", ""
    n = r.n_validas
    if e.tipo == "unica":
        con_datos = [f for f in r.tabla if f.n]
        if e.favorables:
            fav = [r.tabla[k] for k in e.favorables if k < len(r.tabla)]
            n_fav = sum(f.n for f in fav)
            p_fav = 100 * n_fav / n
            nombres = _lista_y([f"«{f.nombre}»" for f in fav])
            if n_fav == n:
                frase = (f"La única persona que responde elige {nombres}." if n == 1 else
                         f"Las {n} personas que responden eligen {nombres} (100 %).")
            else:
                frase = f"De {quienes(n)}, el {pct(p_fav)} ({n_fav}) elige {nombres}."
            resto = [f for f in con_datos if f not in fav]
            if resto:
                partes = [f"un {pct(f.pct)} ({f.n}) «{f.nombre}»" for f in resto]
                resto_txt = ", ".join(partes[:-1]) + " y " + partes[-1] if len(partes) > 1 else partes[0]
                frase += " " + resto_txt[0].upper() + resto_txt[1:] + "."
            return frase, f"{pct(p_fav)} ({n_fav} de {n}): {nombres}"
        orden = sorted(con_datos, key=lambda f: -f.n)
        if len(orden) == 1:
            unica = orden[0]
            frase = (f"La única persona que responde elige «{unica.nombre}»." if n == 1 else
                     f"Las {n} personas que responden eligen «{unica.nombre}» (100 %).")
            return frase, f"100 % ({n} de {n}): «{unica.nombre}»"
        frase = f"De {quienes(n)}, la respuesta más frecuente es «{orden[0].nombre}» ({_cuantas(orden[0], n)})"
        frase += f", seguida de «{orden[1].nombre}» ({_cuantas(orden[1], n)})"
        return frase + ".", f"{pct(orden[0].pct)} ({orden[0].n} de {n}): «{orden[0].nombre}»"
    if e.tipo == "multiple":
        orden = sorted([f for f in r.tabla if f.n], key=lambda f: -f.n)
        frase = f"De {quienes(n)}, la opción más marcada es «{orden[0].nombre}» ({_cuantas(orden[0], n)})"
        if len(orden) > 1:
            frase += f", seguida de «{orden[1].nombre}» ({_cuantas(orden[1], n)})"
        frase += ". Cada persona puede marcar varias opciones, así que los porcentajes no suman 100."
        return frase, f"{pct(orden[0].pct)} ({orden[0].n} de {n}): «{orden[0].nombre}»"
    if e.tipo == "escala":
        con_media = [f for f in r.filas if f.media is not None]
        if not con_media:
            return "Nadie ha puntuado esta pregunta.", ""
        maximo = e.puntuaciones()[-1]
        u = r.umbral
        if len(con_media) == 1:
            f = con_media[0]
            frase = f"Puntuación media: {num(f.media)} sobre {num(maximo)} ({quienes(f.n, 'puntúa', 'puntúan')})."
            if f.pct_umbral is not None:
                n_u = round(f.pct_umbral * f.n / 100)
                frase += f" El {pct(f.pct_umbral)} ({n_u} de {f.n}) puntúa {num(u)} o más."
            return frase, f"media {num(f.media)} sobre {num(maximo)} ({f.n} {_v(f.n, 'persona', 'personas')})"
        alta = max(con_media, key=lambda f: f.media)
        baja = min(con_media, key=lambda f: f.media)
        minimo = min(f.media for f in con_media)
        if u is not None and minimo >= u:
            frase = f"Todos los aspectos valorados obtienen una media de {num(u)} o más sobre {num(maximo)}. "
        else:
            frase = ""
        frase += (f"La media más alta es la de «{alta.etiqueta}» ({num(alta.media)}, {alta.n} "
                  f"{_v(alta.n, 'persona', 'personas')}) y la más baja la de «{baja.etiqueta}» ({num(baja.media)}, "
                  f"{baja.n} {_v(baja.n, 'persona', 'personas')}).")
        return frase, f"medias entre {num(baja.media)} y {num(alta.media)} sobre {num(maximo)}"
    if e.tipo == "numero":
        if not r.numeros:
            return "Nadie ha respondido a esta pregunta.", ""
        m = statistics.fmean(r.numeros)
        frase = (f"Media: {num(m, 1)} (mínimo {min(r.numeros)}, máximo {max(r.numeros)}, "
                 f"mediana {num(statistics.median(r.numeros), 1)}; {len(r.numeros)} "
                 f"{_v(len(r.numeros), 'respuesta', 'respuestas')}).")
        return frase, f"media {num(m, 1)}"
    if e.tipo == "abierta":
        if not r.n_escritos:
            return "Nadie ha escrito nada en esta pregunta.", ""
        personas = "persona ha" if r.n_escritos == 1 else "personas han"
        return f"{r.n_escritos} {personas} escrito una respuesta.", ""
    return "", ""


def conclusiones_automaticas(resumenes: list[ResumenPregunta]) -> str:
    """Lista de puntos clave, como base para el apartado de conclusiones (el usuario puede editarla)."""
    lineas = []
    for r in resumenes:
        if r.destacado and r.elemento.tipo in ("unica", "escala") and (r.elemento.favorables or r.elemento.tipo == "escala"):
            texto = r.elemento.texto.rstrip(":").rstrip()
            lineas.append(f"- {r.elemento.numero} {texto} → {r.destacado}.".replace("  ", " "))
    return "\n".join(lineas)


def grafico_por_defecto(r: ResumenPregunta, elegido: str | None = None) -> str:
    """Tipo de gráfico a usar: el elegido (o el guardado en la pregunta) o, si es «auto», el más adecuado."""
    e = r.elemento
    elegido = elegido or e.grafico or "auto"
    if elegido != "auto":
        return elegido
    if e.tipo == "unica":
        return "quesito" if len(e.opciones) <= 5 else "barras_h"
    if e.tipo == "multiple":
        return "barras_h"
    if e.tipo == "escala":
        return "apiladas" if len(e.filas) > 1 else "barras"
    if e.tipo == "numero":
        return "barras"
    return "ninguno"
