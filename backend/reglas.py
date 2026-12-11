"""Catálogos de demostración para clasificar la transcripción completa."""
from collections import Counter
from dataclasses import dataclass
import re
import unicodedata


SIN_TEMA = "Tema no identificado"
FACTURACION = "facturación"
DATOS = "datos personales"
SALDO = "saldo"


@dataclass(frozen=True)
class Regla:
    expresiones: tuple[str, ...]
    categoria: str | None = None
    tema: str | None = None


@dataclass(frozen=True)
class Catalogo:
    temas: tuple[str, ...]
    reglas: tuple[Regla, ...]


# Las definiciones de una revisión publicada se conservan para sus reintentos.
REGLAS_V1 = (
    Regla(("cobraron dos veces", "cobraron doble", "cobraron de más", "cobro duplicado",
           "cargo duplicado", "doble cobro", "cobro indebido", "cobro incorrecto"),
          "reclamo", FACTURACION),
    Regla(("cuál es mi saldo", "cuánto saldo tengo", "consultar mi saldo", "saber mi saldo",
           "ver mi saldo"), "consulta", SALDO),
    Regla(("actualizar mi dirección", "actualizar la dirección", "cambiar mi dirección",
           "cambiar la dirección", "cambio de dirección", "actualizar mis datos"),
          "solicitud", DATOS),
    Regla(("reclamo", "reclamación", "queja"), "reclamo"),
    Regla(("consulta", "consultar"), "consulta"),
    Regla(("solicitud", "solicitar"), "solicitud"),
    Regla(("cobro", "cobros", "factura", "facturas", "facturación"), tema=FACTURACION),
    Regla(("saldo",), tema=SALDO),
    Regla(("dirección", "datos personales"), tema=DATOS),
)

CATALOGOS = {
    "empresa_a": {
        "v1": Catalogo(
            (FACTURACION, DATOS, SALDO),
            REGLAS_V1 + (Regla(("boleta", "boletas"), tema=FACTURACION),),
        ),
    },
    "empresa_b": {
        "v1": Catalogo(
            (DATOS, FACTURACION, SALDO),
            REGLAS_V1 + (
                Regla(("me debitaron dos veces", "débito repetido"), "reclamo", FACTURACION),
                Regla(("cambio de domicilio", "actualizar mi domicilio", "cambiar mi domicilio"),
                      "solicitud", DATOS),
                Regla(("domicilio",), tema=DATOS),
            ),
        ),
    },
}
REVISIONES_ACTIVAS = {"empresa_a": "v1", "empresa_b": "v1"}


def palabras(texto):
    normalizado = unicodedata.normalize("NFKD", texto.casefold())
    sin_acentos = "".join(letra for letra in normalizado
                          if not unicodedata.category(letra).startswith("M"))
    return tuple(re.findall(r"[^\W_]+", sin_acentos))


def revision(empresa):
    try:
        return REVISIONES_ACTIVAS[empresa]
    except KeyError:
        raise ValueError("La empresa no tiene catálogo activo.") from None


def clasificar(texto, empresa, revision):
    try:
        catalogo = CATALOGOS[empresa][revision]
    except KeyError:
        raise ValueError("La revisión del catálogo no existe para la empresa.") from None

    tokens = palabras(texto)
    reglas = {palabras(expresion): regla for regla in catalogo.reglas
              for expresion in regla.expresiones}
    largos = sorted({len(expresion) for expresion in reglas}, reverse=True)
    posiciones_ocupadas = set()
    frecuencias = Counter()
    temas = Counter()
    temas_especificos = Counter()
    intenciones = set()

    # Los términos genéricos contenidos en una expresión específica se cuentan una sola vez.
    for largo in largos:
        for inicio in range(len(tokens) - largo + 1):
            expresion = tokens[inicio:inicio + largo]
            regla = reglas.get(expresion)
            if regla is None:
                continue
            intervalo = range(inicio, inicio + largo)
            if posiciones_ocupadas.intersection(intervalo):
                continue
            posiciones_ocupadas.update(intervalo)
            frecuencias[" ".join(expresion)] += 1
            if regla.categoria:
                intenciones.add(regla.categoria)
            if regla.tema:
                temas[regla.tema] += 1
                if regla.categoria:
                    temas_especificos[regla.tema] += 1

    tema = max(catalogo.temas, key=lambda valor: (temas_especificos[valor], temas[valor]))
    categoria = "mixta" if len(intenciones) > 1 else next(iter(intenciones), "indeterminada")
    return dict(categoria=categoria, tema=tema if temas[tema] else SIN_TEMA,
                frecuencias=dict(frecuencias))
