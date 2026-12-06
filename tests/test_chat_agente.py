"""Candidata B del chat: el agente encadena pedidos, con los mismos controles que el flujo fijo."""

import json

from adapters_falsos import ClaudeFalso

from relevo import chat_agente
from relevo.reglas import ReglasInvalidas


class Datos:
    def __init__(self, fallas=0):
        self.simulaciones = []
        self.fallas = fallas

    def flujos(self):
        return {"pyme": "PyME"}

    def contexto_reglas(self, flujo):
        return "reglas de pyme"

    def simular(self, flujo, origen, operaciones, version):
        self.simulaciones.append(list(operaciones))
        if len(self.simulaciones) <= self.fallas:
            raise ReglasInvalidas("foo no está en el catálogo")
        return {"aprobadas": 700 + len(self.simulaciones)}


def sim(valor):
    return json.dumps(
        {"analisis": "simulacion", "flujo": "pyme", "cambios": [{"op": "poner", "ruta": "x", "valor": valor}]}
    )


RESPONDER = '{"analisis": "responder"}'


def test_encadena_pasos_y_explica_con_todos_los_resultados():
    cliente = ClaudeFalso(sim(1), sim(2), RESPONDER, "Con 1 aprueba 701 y con 2, 702.")
    datos = Datos()

    respuesta = chat_agente.responder("¿Con 1 o con 2?", [], datos, cliente)

    assert len(datos.simulaciones) == 2 and respuesta.aviso is None
    assert respuesta.plan.cambios[0]["valor"] == 2 and respuesta.resultado == {"aprobadas": 702}
    assert '"resultado":{"aprobadas":701}' in cliente.pedidos[1]["prompt"]
    assert "te quedan 5" in cliente.pedidos[1]["prompt"] and "nada más" in cliente.pedidos[0]["sistema"]
    assert '"pasos"' in cliente.pedidos[3]["prompt"] and "No sumes" in cliente.pedidos[3]["sistema"]


def test_un_error_vuelve_como_resultado_del_paso():
    cliente = ClaudeFalso(sim(1), sim(1), RESPONDER, "Aprueba 702.")
    datos = Datos(fallas=1)

    respuesta = chat_agente.responder("¿Y si…?", [], datos, cliente)

    assert '"error":"foo no está en el catálogo"' in cliente.pedidos[1]["prompt"] and respuesta.error is None


def test_el_control_de_unidades_no_deja_correr_el_pedido():
    cliente = ClaudeFalso(sim(0.01), sim(0.12), RESPONDER, "Aprueba 701.")
    datos = Datos()

    chat_agente.responder("¿Y con 12 %?", [], datos, cliente)

    assert [s[0]["valor"] for s in datos.simulaciones] == [0.12]
    assert "porcentaje va como fracción" in cliente.pedidos[1]["prompt"]


def test_corta_en_el_maximo_de_pasos():
    cliente = ClaudeFalso(*[sim(i) for i in range(1, 10)], "Aprueba 706.")
    datos = Datos()
    cliente.respuestas[chat_agente.MAXIMO_PASOS] = "Aprueba 706."

    chat_agente.responder("¿Y si…?", [], datos, cliente)

    assert len(datos.simulaciones) == chat_agente.MAXIMO_PASOS
    assert len(cliente.pedidos) == chat_agente.MAXIMO_PASOS + 1


def test_sin_pasos_explica_sin_resultado():
    cliente = ClaudeFalso('{"analisis": "ninguno", "motivo": "saludo"}', "Hola.")

    respuesta = chat_agente.responder("Hola", [], Datos(), cliente)

    assert respuesta.texto == "Hola." and respuesta.plan.analisis == "ninguno" and respuesta.resultado is None


def test_servicio_elige_la_candidata_por_entorno(monkeypatch):
    from relevo import servicio as modulo

    llamados = []
    monkeypatch.setattr(modulo.chat_agente, "responder", lambda *a: llamados.append("agente"))
    monkeypatch.setattr(modulo.chat_datos, "responder", lambda *a: llamados.append("flujo"))
    falso = type("S", (), {"cliente_claude": None})()
    for modo in ("agente", "flujo"):
        monkeypatch.setenv("RELEVO_CHAT", modo)
        modulo.Servicio.preguntar_datos(falso, [], "¿?")
    assert llamados == ["agente", "flujo"]
