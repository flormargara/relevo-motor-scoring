"""Los controles del chat que no dependen del modelo: cifras, unidades, encabezado y propuesta."""

import json

import pytest
from adapters_falsos import ClaudeFalso

from relevo import cifras
from relevo.chat_datos import Plan, Propuesta, Respuesta, control_de_unidades, cortes_de_rating, responder


@pytest.mark.parametrize(
    "texto, valores",
    [
        ("La tasa pasa de 56,8 % a 46,9 %.", [56.8, 46.9]),
        ("Unos 11.206 millones.", [11206e6]),
        ("De 821.189.000 a 841.819.000.", [821189000, 841819000]),
        ("PD de 0.021, en la versión 1.0.0 de pyme.v5, cohorte 2026-04.", [0.021]),
        ("Son 3 mil.", [3000]),
    ],
)
def test_numeros(texto, valores):
    assert [v for _, v, _ in cifras.numeros(texto)] == pytest.approx(valores)


def test_sin_respaldo():
    respaldo = cifras.valores({"tasa": 0.568, "monto": 11206455000, "por_rating": {"A": 5, "B": 3}})
    assert cifras.sin_respaldo("De 56,8 %, unos 11.206 millones, 5 en A.", respaldo) == []
    assert cifras.sin_respaldo("De 11.206 a 11.206 millones.", respaldo) == []
    assert cifras.sin_respaldo("Con IC 95 %, 30+ días en 3 meses y 12 meses.", respaldo) == []
    assert cifras.sin_respaldo("Sube a 61 % y suman 8.", respaldo) == ["61", "8"]
    assert cifras.sin_respaldo("Baja 9,9 puntos.", cifras.valores({"x": 9.87})) == []  # redondeo
    assert cifras.sin_respaldo("Baja 9,8 puntos.", cifras.valores({"x": 9.87})) == ["9,8"]


def test_los_largos_de_las_listas_y_las_palabras_respaldan():
    assert cifras.sin_respaldo("Hay 3 cambios.", cifras.valores({"c": [1, 2, 4]})) == []
    assert cifras.sin_respaldo("Los cinco ratings.", cifras.valores("los cinco peores")) == []


@pytest.mark.parametrize(
    "pregunta, valor, error",
    [
        ("¿Y si la tasa mínima es 12 %?", 0.01, "en las reglas un porcentaje va como fracción (0.12)"),
        ("¿Y si la tasa mínima es 12 %?", 0.12, None),
        ("¿Y si la tasa mínima es 12 %?", 12, None),  # fuera de (0, 1]: no es fracción
        ("¿Y si la tasa mínima es 0,12?", 0.01, None),  # sin "%" no se controla
    ],
)
def test_control_de_unidades(pregunta, valor, error):
    plan = Plan("simulacion", flujo="pyme", origen="cambios", cambios=({"op": "poner", "ruta": "x", "valor": valor},))
    resultado = control_de_unidades(plan, pregunta)
    assert (resultado is None) == (error is None)
    if error:
        assert error in resultado


def test_un_error_de_unidades_se_vuelve_a_planificar():
    mal = {"analisis": "simulacion", "flujo": "pyme", "cambios": [{"op": "poner", "ruta": "x", "valor": 0.01}]}
    bien = {**mal, "cambios": [{"op": "poner", "ruta": "x", "valor": 0.12}]}
    cliente = ClaudeFalso(json.dumps(mal), json.dumps(bien), "Listo.")
    datos = DatosQueSimulan()

    respuesta = responder("¿Y con 12 %?", [], datos, cliente)

    assert datos.simulaciones[0][2][0]["valor"] == 0.12
    assert "porcentaje va como fracción" in cliente.pedidos[1]["prompt"] and respuesta.aviso is None


class DatosQueSimulan:
    def __init__(self):
        self.simulaciones = []

    def flujos(self):
        return {"pyme": "PyME"}

    def contexto_reglas(self, flujo):
        return ""

    def simular(self, flujo, origen, operaciones, version):
        self.simulaciones.append((flujo, origen, list(operaciones), version))
        return {"aprobadas": 704, "tasa_aprobacion": 0.4693}


def test_una_cifra_sin_respaldo_se_reescribe_una_vez():
    plan = json.dumps(
        {"analisis": "simulacion", "flujo": "pyme", "cambios": [{"op": "poner", "ruta": "x", "valor": 1}]}
    )
    cliente = ClaudeFalso(plan, "Aprueba 61 %.", "Aprueba 46,9 %.")

    respuesta = responder("¿Cuánto aprobaría?", [], DatosQueSimulan(), cliente)

    assert respuesta.texto == "Aprueba 46,9 %." and respuesta.aviso is None
    assert "cifras que no están en el resultado: 61" in cliente.pedidos[2]["prompt"]


def test_si_sigue_sin_respaldo_sale_con_aviso_y_sin_borrador():
    plan = json.dumps(
        {"analisis": "simulacion", "flujo": "pyme", "cambios": [{"op": "poner", "ruta": "x", "valor": 1}]}
    )
    cliente = ClaudeFalso(plan, "Baja 9,9 puntos.")

    respuesta = responder("¿Y si…?", [], DatosQueSimulan(), cliente)

    assert respuesta.aviso and "9,9" in respuesta.aviso
    assert respuesta.cambios_para_el_borrador() == [{"op": "poner", "ruta": "x", "valor": 1}]  # la pantalla lo oculta


def test_cortes_de_rating():
    contenido = {"politica": {"spread_por_rating": {"A": 0.1, "B": 0.2, "C": 0.3}, "rechazar_ratings": ["D", "E"],
                              "derivar_ratings": ["X"]}}  # fmt: skip
    puntos, spread = cortes_de_rating(contenido)

    assert spread == 0.3
    assert [p["etiqueta"] for p in puntos] == [
        "rechaza desde B", "rechaza desde C", "rechaza desde D (vigente)", "rechaza desde E", "no rechaza ningún rating"
    ]  # fmt: skip
    assert puntos[2]["cambios"] == []
    assert puntos[0]["cambios"] == [{"op": "poner", "ruta": "politica.rechazar_ratings", "valor": ["B", "C", "D", "E"]}]
    assert puntos[3]["cambios"][1]["valor"] == {"A": 0.1, "B": 0.2, "C": 0.3, "D": 0.3}


def test_la_pantalla_dibuja_la_propuesta_como_curva_y_el_borrador_lleva_el_elegido():
    curva = object()
    cambios = [[{"op": "poner", "ruta": "a"}], [], [{"op": "poner", "ruta": "b"}]]
    propuesta = Propuesta("pyme", {"metrica": "pd_corregida_promedio", "maximo": 0.03}, curva, cambios,
                          [True, True, True], 2, 0.3)  # fmt: skip
    respuesta = Respuesta("x", Plan("propuesta", flujo="pyme"), propuesta)

    assert respuesta.para_la_tabla() == ("curva", curva)
    assert respuesta.cambios_para_el_borrador() == [{"op": "poner", "ruta": "b"}]
    vigente = Respuesta("x", Plan("propuesta", flujo="pyme"), Propuesta("pyme", {}, curva, cambios, [], 1, 0.3))
    assert vigente.cambios_para_el_borrador() is None


def test_una_diferencia_negativa_se_cita_sin_signo():
    respaldo = cifras.valores({"diferencias": {"tasa_aprobacion_en_puntos": -7.3}})
    assert cifras.sin_respaldo("La tasa baja 7,3 puntos.", respaldo) == []


def test_la_reescritura_no_se_menciona_en_la_respuesta():
    plan = json.dumps(
        {"analisis": "simulacion", "flujo": "pyme", "cambios": [{"op": "poner", "ruta": "x", "valor": 1}]}
    )
    cliente = ClaudeFalso(plan, "Aprueba 61 %.", "Aprueba 46,9 %.")

    responder("¿Cuánto aprobaría?", [], DatosQueSimulan(), cliente)

    assert "no la menciones" in cliente.pedidos[2]["prompt"]
