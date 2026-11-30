"""Resultados de un grupo de personas (por ejemplo, solo mujeres o solo mayores de 65) y comparación
entre grupos, según la respuesta a una pregunta del propio cuestionario."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field

import pandas as pd

from .analisis import num, pct, resumir
from .modelo import Elemento, Encuesta
from .resultados import Consolidado

TIPOS_GRUPO = ("unica", "multiple", "numero")


@dataclass
class Filtro:
    pregunta: str  # id de la pregunta que define el grupo
    opciones: list[int] = field(default_factory=list)  # respuesta única o múltiple: opciones del grupo
    minimo: int | None = None  # número (edad, años…): rango del grupo
    maximo: int | None = None

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> Filtro | None:
        return cls(**d) if d else None

    def descripcion(self, enc: Encuesta) -> str:
        e = enc.pregunta(self.pregunta)
        nombre = f"{e.numero} {e.texto}".strip().rstrip(":")
        if e.tipo == "numero":
            if self.minimo is not None and self.maximo is not None:
                valor = f"de {self.minimo} a {self.maximo}"
            elif self.minimo is not None:
                valor = f"{self.minimo} o más"
            elif self.maximo is not None:
                valor = f"hasta {self.maximo}"
            else:
                valor = "cualquier valor"
        else:
            valor = " o ".join(f"«{e.opciones[k]}»" for k in self.opciones if k < len(e.opciones))
        return f"{nombre} → {valor}"

    def cumple(self, respuesta) -> bool:
        v = respuesta.valor
        if respuesta.tipo == "unica":
            return v is not None and v in self.opciones
        if respuesta.tipo == "multiple":
            return bool(set(v or []) & set(self.opciones))
        if respuesta.tipo == "numero":
            return v is not None and (self.minimo is None or v >= self.minimo) and (
                self.maximo is None or v <= self.maximo)
        return False


def preguntas_para_grupos(enc: Encuesta) -> list[Elemento]:
    return [e for e in enc.preguntas if e.tipo in TIPOS_GRUPO]


def aplicar_filtro(cons: Consolidado, enc: Encuesta, filtro: Filtro | None) -> Consolidado:
    """El mismo consolidado, pero contando solo los cuestionarios del grupo."""
    if filtro is None or filtro.pregunta not in {e.id for e in enc.preguntas}:
        return cons
    fuera = [c.id for c in cons.cuestionarios
             if not filtro.cumple(cons.respuestas[c.id][filtro.pregunta])]
    return dataclasses.replace(cons, fuera_de_grupo=fuera, grupo=filtro.descripcion(enc))


def grupos_de(enc: Encuesta, pregunta_id: str) -> list[tuple[str, Filtro]]:
    """Un grupo por cada opción de la pregunta (nombre del grupo, filtro)."""
    e = enc.pregunta(pregunta_id)
    return [(o, Filtro(pregunta_id, [k])) for k, o in enumerate(e.opciones)]


def tablas_por_grupos(enc: Encuesta, cons: Consolidado, pregunta_id: str) -> list[tuple[Elemento, pd.DataFrame]]:
    """Para cada pregunta, una tabla con el resultado de cada grupo en columnas.

    En las respuestas únicas y múltiples, el porcentaje de cada opción (sobre quienes responden en ese
    grupo); en las valoraciones, la media de cada aspecto. La primera fila dice cuántas personas responden
    en cada grupo, para saber cuánto pesa cada porcentaje."""
    grupos = [(nombre, resumir(enc, aplicar_filtro(cons, enc, f))) for nombre, f in grupos_de(enc, pregunta_id)]
    total = resumir(enc, cons)
    salida = []
    for i, e in enumerate(enc.preguntas):
        if e.id == pregunta_id or e.tipo not in ("unica", "multiple", "escala"):
            continue
        columnas = [("Todas", total[i])] + [(nombre, res[i]) for nombre, res in grupos]
        filas = []
        if e.tipo in ("unica", "multiple"):
            filas.append({"": "Personas que responden", **{n: str(r.n_validas) for n, r in columnas}})
            for k, o in enumerate(e.opciones):
                filas.append({"": o, **{n: pct(r.tabla[k].pct) if r.n_validas else "–" for n, r in columnas}})
        else:
            for k, etq in enumerate(e.filas):
                filas.append({"": f"{etq or 'Puntuación'}: media (personas)",
                              **{n: f"{num(r.filas[k].media)} ({r.filas[k].n})" if r.filas[k].n else "–"
                                 for n, r in columnas}})
        salida.append((e, pd.DataFrame(filas)))
    return salida
