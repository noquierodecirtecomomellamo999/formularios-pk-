"""Datos comunes del informe (PDF, Word y Excel): resúmenes, ficha técnica, textos, grupo y comparación."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from . import comparar as cmp
from .almacen import Almacen
from .analisis import ResumenPregunta, conclusiones_automaticas, resumir
from .grupos import Filtro, aplicar_filtro
from .modelo import Encuesta
from .resultados import Consolidado, consolidar

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]


def fecha_larga(d: date) -> str:
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


def textos_por_defecto(enc, cons: Consolidado, resumenes: list[ResumenPregunta]) -> dict:
    hoy = date.today()
    n = len(cons.validos)
    programa = f" ({enc.subtitulo})" if enc.subtitulo else ""
    return {
        "titulo": f"{enc.titulo} — Resultados",
        "introduccion": (f"Encuesta realizada en {MESES[hoy.month - 1]} de {hoy.year} a {n} "
                         f"{'persona' if n == 1 else 'personas'}{programa}. {enc.introduccion}").strip(),
        "conclusiones": conclusiones_automaticas(resumenes),
        "cierre": "",
        "incluir_recortes": True,
    }


@dataclass
class DatosInforme:
    enc: Encuesta
    cons: Consolidado
    resumenes: list[ResumenPregunta]
    textos: dict
    ficha: list[tuple[str, str]]
    comparaciones: dict[str, cmp.Comparacion] = field(default_factory=dict)
    nombre_comparacion: str = ""

    @property
    def por_id(self) -> dict[str, ResumenPregunta]:
        return {r.elemento.id: r for r in self.resumenes}

    def evolucion(self) -> list[tuple[str, str, str, str, str]]:
        """Tabla resumen de la comparación: (pregunta, qué se compara, ahora, antes, diferencia)."""
        filas = []
        for r in self.resumenes:
            c = self.comparaciones.get(r.elemento.id)
            if c:
                e = r.elemento
                for k, (que, ahora, antes, dif) in enumerate(c.resumen):
                    filas.append((f"{e.numero} {e.texto}".strip() if k == 0 else "", que, ahora, antes, dif))
        return filas


def _resumenes_otra(almacen: Almacen, otra_id: str, enc: Encuesta, filtro: Filtro | None):
    otra = almacen.cargar(otra_id)
    cons_otra = consolidar(almacen, otra_id, otra)
    if filtro is not None:
        # El mismo grupo en la otra encuesta, si tiene esa pregunta con las mismas opciones
        par = cmp.emparejar(enc, otra).get(filtro.pregunta)
        if par:
            cons_otra = aplicar_filtro(cons_otra, otra, Filtro(par, list(filtro.opciones), filtro.minimo,
                                                               filtro.maximo))
    return otra, resumir(otra, cons_otra)


def preparar(almacen: Almacen, encuesta_id: str, textos: dict | None = None,
             filtro: Filtro | None = None, cons: Consolidado | None = None) -> DatosInforme:
    """``cons``: consolidado ya calculado (para no repetirlo en la pantalla de resultados)."""
    enc = almacen.cargar(encuesta_id)
    cons_todos = cons if cons is not None else consolidar(almacen, encuesta_id, enc)
    cons = aplicar_filtro(cons_todos, enc, filtro)
    resumenes = resumir(enc, cons)
    t = textos_por_defecto(enc, cons, resumenes)
    guardados = textos if textos is not None else almacen.textos_informe(encuesta_id)
    t.update({k: v for k, v in guardados.items() if v is not None})

    revisadas = sum(1 for d in cons.dudas if cons.respuestas[d.cuestionario][d.pregunta].estado == "revisado")
    ficha = [("Cuestionarios analizados", str(len(cons.validos)))]
    if cons.grupo:
        ficha = [("Grupo analizado", cons.grupo),
                 ("Cuestionarios del grupo", f"{len(cons.validos)} de {len(cons_todos.validos)}")]
    ficha.append(("Fecha del informe", fecha_larga(date.today())))
    if cons.n_descartados:
        ficha.append(("Cuestionarios descartados (no cuentan)", str(cons.n_descartados)))
    if cons.errores:
        ficha.append(("Páginas escaneadas que no se pudieron leer", str(len(cons.errores))))
    if revisadas:
        ficha.append(("Respuestas comprobadas a mano", str(revisadas)))
    if cons.dudas_pendientes:
        ficha.append(("Respuestas dudosas sin revisar (se usa la lectura automática)",
                      str(len(cons.dudas_pendientes))))

    datos = DatosInforme(enc, cons, resumenes, t, ficha)
    otra_id = t.get("comparar_con")
    if otra_id and otra_id != encuesta_id and almacen.existe(otra_id):
        otra, res_otra = _resumenes_otra(almacen, otra_id, enc, filtro)
        datos.nombre_comparacion = t.get("nombre_comparacion") or cmp.nombre_corto(enc, otra)
        datos.comparaciones = cmp.comparar(enc, resumenes, otra, res_otra, datos.nombre_comparacion)
        n_otra = max((r.n_total for r in res_otra), default=0)
        ficha.append(("Comparación con", f"{datos.nombre_comparacion} ({n_otra} cuestionarios)"))
    return datos


# --------------------------------------------------------------------------- tablas en texto (Word)
@dataclass
class TablaTexto:
    cabecera: list[str]
    filas: list[list[str]]
    totales: int = 0  # filas finales de resumen (total, sin respuesta)
    anchos_cm: list[float] | None = None


def tablas_pregunta(r: ResumenPregunta) -> list[TablaTexto]:
    """Las mismas tablas que el informe PDF, en texto plano."""
    from .analisis import num, pct

    e = r.elemento
    if e.tipo in ("unica", "multiple"):
        filas = [[f.etiqueta, str(f.n), pct(f.pct)] for f in r.tabla]
        if e.tipo == "unica":
            filas.append(["Total que responde", str(r.n_validas), "100 %" if r.n_validas else ""])
        else:
            filas.append(["Personas que responden (pueden marcar varias)", str(r.n_validas), ""])
        totales = 1
        if r.n_blanco:
            filas.append(["Sin respuesta (no cuenta en los %)", str(r.n_blanco), ""])
            totales += 1
        return [TablaTexto(["Respuesta", "Personas", "% de quienes responden"], filas, totales, [9.5, 2.5, 4])]
    if e.tipo == "escala":
        multi = len(r.filas) > 1
        cab = (["Aspecto"] if multi else []) + ["Media", "Mediana", f"% que puntúa {num(r.umbral)} o más", "Puntúan"]
        cab += [" / ".join(e.extras)] if e.extras else []
        cab.append("En blanco")
        filas = []
        for f in r.filas:
            fila = ([f.etiqueta] if multi else []) + [num(f.media), num(f.mediana), pct(f.pct_umbral), str(f.n)]
            fila += [str(f.n_extras)] if e.extras else []
            fila.append(str(f.n_blanco))
            filas.append(fila)
        tablas = [TablaTexto(cab, filas)]
        etiquetas = list(e.valores) + list(e.extras)
        if multi:
            tablas.append(TablaTexto(["Personas que dan cada puntuación"] + etiquetas,
                                     [[f.etiqueta] + [str(d.n) if d.n else "·" for d in f.distribucion]
                                      for f in r.filas]))
        else:
            f = r.filas[0]
            nval = len(e.valores)
            dist = [[d.etiqueta, str(d.n), pct(100 * d.n / f.n) if f.n else "–"] for d in f.distribucion[:nval]]
            dist.append(["Total que puntúa", str(f.n), "100 %" if f.n else ""])
            totales = 1
            for d in f.distribucion[nval:]:
                dist.append([f"{d.etiqueta} (no cuenta en la media)", str(d.n), ""])
                totales += 1
            if f.n_blanco:
                dist.append(["Sin respuesta (no cuenta en la media)", str(f.n_blanco), ""])
                totales += 1
            tablas.append(TablaTexto(["Puntuación", "Personas", "% de quienes puntúan"], dist, totales, [6, 2.5, 4]))
        return tablas
    if e.tipo == "numero" and r.numeros:
        import statistics

        return [TablaTexto(["Responden", "Media", "Mediana", "Mínimo", "Máximo"],
                           [[str(len(r.numeros)), num(statistics.fmean(r.numeros), 1),
                             num(statistics.median(r.numeros), 1), str(min(r.numeros)), str(max(r.numeros))]])]
    return []


PUNTOS_COMO_LEER = [
    ("todas", "<b>Personas</b>: cuántas personas eligen cada respuesta."),
    ("todas", "<b>Porcentajes</b>: se calculan sobre las personas que <b>responden</b> a cada pregunta, no sobre "
              "el total de cuestionarios. Quien deja una pregunta en blanco aparece aparte, como «Sin respuesta», y "
              "no cuenta en los porcentajes. Debajo de cada pregunta se indica cuántas personas responden."),
    ("multiple", "En las preguntas en las que se pueden marcar <b>varias opciones</b>, cada porcentaje es la parte "
                 "de las personas que marca esa opción, así que la suma pasa de 100."),
    ("escala", "<b>Puntuaciones</b>: la <b>media</b> es el promedio de las puntuaciones; la <b>mediana</b> es la del "
               "medio (la mitad de las personas puntúa eso o más); también se da el porcentaje que puntúa alto y "
               "cuántas personas dan cada puntuación. Las respuestas como «No usa» no cuentan en la media."),
    ("todas", "Con <b>menos de 10 respuestas</b> cada persona pesa mucho en los porcentajes (con 3 personas, cada "
              "una es un 33 %): se avisa en la pregunta y conviene leer esos datos con cautela."),
]


def puntos_como_leer(enc: Encuesta, comparacion: bool = False) -> list[str]:
    tipos = {e.tipo for e in enc.preguntas}
    puntos = [t for clave, t in PUNTOS_COMO_LEER if clave == "todas" or clave in tipos]
    if comparacion:
        puntos.append("<b>Comparación</b>: junto a cada pregunta se da el resultado de la otra encuesta. Las "
                      "diferencias de porcentaje se dan en <b>puntos</b> (de 70 % a 75 % son +5 puntos).")
    return puntos
