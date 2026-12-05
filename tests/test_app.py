"""App web: todas las pantallas, con fuentes y agente falsos."""

import json
import re

import pytest
import yaml
from adapters_falsos import ClaudeFalso, FabricaFalsa
from fastapi.testclient import TestClient

from conftest import BASE_PYME, CUIL_MONOTRIBUTISTA, CUIT_PYME
from relevo.app import crear_app
from relevo.consultor import SinAntecedentes
from relevo.consultor_real import cargar_config_fuentes
from relevo.presentacion import pesos, porcentaje
from relevo.repositorio import Repositorio
from relevo.servicio import Servicio

FUENTES_PYME = {k: v for k, v in BASE_PYME.items() if k != "documentos"}


@pytest.fixture
def cliente(tmp_path):
    def armar(agente=None, **cambios):
        servicio = Servicio(
            Repositorio(),
            adapters=FabricaFalsa(FUENTES_PYME, **cambios),
            config_fuentes=cargar_config_fuentes(),
            dormir=lambda s: None,
            cliente_claude=agente,
            directorio_documentos=tmp_path,
        )
        return TestClient(crear_app(servicio)), servicio

    return armar


def alta(cliente, files=None, **campos):
    datos = {
        "cuit": CUIT_PYME,
        "segmento": "pyme",
        "monto": "10000000",
        "plazo_meses": "12",
        "ventas_anuales": "240000000",
    } | campos
    return cliente.post("/solicitudes", data=datos, files=files, follow_redirects=False)


def test_bandeja_vacia(cliente):
    respuesta = cliente()[0].get("/")

    assert respuesta.status_code == 200
    assert "No hay solicitudes" in respuesta.text


def test_las_pestanas_separan_alta_historico_y_backoffice(cliente):
    http, _ = cliente()

    historico, nueva = http.get("/").text, http.get("/nueva").text

    assert 'name="cuit"' in nueva and 'name="q"' not in nueva
    assert 'name="q"' in historico and 'name="cuit"' not in historico
    for pagina in (historico, nueva, http.get("/reglas").text):
        assert ">Nueva solicitud</a>" in pagina and ">Histórico</a>" in pagina and ">Backoffice</a>" in pagina
        assert ">Monitoreo</a>" in pagina and ">Chat with your data</a>" in pagina
        assert ">Reglas</a>" not in pagina
    assert 'class="activo">Backoffice' in http.get("/reglas").text


def test_el_historico_muestra_veinte_y_busca(cliente):
    http, servicio = cliente()
    ids = [servicio.alta(f"3071234{i:04d}", "pyme", 1_000_000, 12) for i in range(25)]

    pagina = http.get("/").text
    assert pagina.count('/evaluar"') == 20
    assert "Mostrando 20 de 25" in pagina
    assert "Evaluar pendientes (25)" in pagina
    assert "limite=40" in pagina  # ver más

    assert http.get("/?limite=40").text.count('/evaluar"') == 25
    buscada = http.get("/", params={"q": "30-71234-0007"}).text
    assert ids[7] in buscada and ids[8] not in buscada
    assert "Ninguna solicitud coincide" in http.get("/", params={"q": "nada"}).text


def test_alta_evalua_y_muestra_el_caso(cliente):
    http, _ = cliente()

    respuesta = alta(http)
    assert respuesta.status_code == 303
    caso = http.get(respuesta.headers["location"])

    assert caso.status_code == 200
    assert "APROBADO" in caso.text
    assert "identificacion_invalida" in caso.text  # la traza
    assert "$ 10.000.000" in caso.text  # la oferta
    assert "pyme.v5" in caso.text
    assert "respuesta cruda" in caso.text

    bandeja = http.get("/")
    assert CUIT_PYME in bandeja.text and "APROBADO" in bandeja.text


def test_alta_de_persona_humana_sin_consentimiento_muestra_el_error(cliente):
    respuesta = alta(cliente()[0], cuit=CUIL_MONOTRIBUTISTA, segmento="monotributista")

    assert respuesta.status_code == 400
    assert "consentimiento" in respuesta.text
    assert CUIL_MONOTRIBUTISTA in respuesta.text  # conserva lo que se cargó


def test_derivado_permite_registrar_la_resolucion(cliente):
    http, servicio = cliente(cendeu=SinAntecedentes())
    caso_url = alta(http).headers["location"]
    id = caso_url.rsplit("/", 1)[1]
    evaluacion_id = servicio.repositorio.ultima_evaluacion(id).id

    assert "DERIVAR" in http.get(caso_url).text
    respuesta = http.post(
        f"/solicitudes/{id}/resolucion",
        follow_redirects=False,
        data={
            "evaluacion_id": evaluacion_id,
            "decision": "aprobar",
            "motivo": "conozco al cliente",
            "analista": "Flor",
        },
    )
    assert respuesta.status_code == 303

    caso = http.get(caso_url).text
    assert "conozco al cliente" in caso and "no reemplaza el veredicto" in caso


def test_no_se_resuelve_un_aprobado(cliente):
    http, servicio = cliente()
    id = alta(http).headers["location"].rsplit("/", 1)[1]
    evaluacion_id = servicio.repositorio.ultima_evaluacion(id).id

    respuesta = http.post(
        f"/solicitudes/{id}/resolucion",
        data={"evaluacion_id": evaluacion_id, "decision": "aprobar", "motivo": "x", "analista": "y"},
    )

    assert respuesta.status_code == 400


def test_reevaluar_y_ver_una_evaluacion_anterior(cliente):
    http, servicio = cliente()
    caso_url = alta(http).headers["location"]
    id = caso_url.rsplit("/", 1)[1]
    primera = servicio.repositorio.ultima_evaluacion(id).id

    http.post(f"/solicitudes/{id}/evaluar")
    caso = http.get(caso_url).text
    anterior = http.get(f"{caso_url}?evaluacion={primera}").text

    assert "Evaluaciones" in caso
    assert "evaluación anterior" in anterior
    assert http.get(f"{caso_url}?evaluacion=9999").status_code == 404


def test_borrar(cliente):
    http, _ = cliente()
    caso_url = alta(http).headers["location"]

    http.post(f"{caso_url}/borrar")

    assert http.get(caso_url).status_code == 404
    assert "No hay solicitudes" in http.get("/").text


def test_evaluar_pendientes(cliente):
    http, servicio = cliente()
    servicio.cargar_precargados()
    assert "Evaluar pendientes" in http.get("/").text

    http.post("/evaluar-pendientes")

    assert all(f.veredicto for f in servicio.repositorio.bandeja())


@pytest.mark.parametrize("segmento", ["pyme", "monotributista"])
def test_pantalla_de_reglas(cliente, segmento):
    pagina = cliente()[0].get(f"/reglas?flujo={segmento}").text

    assert {"pyme": "pyme.v5", "monotributista": "monotributista.v6"}[segmento] in pagina
    assert "situacion_bcra_3_o_peor" in pagina
    assert "AUC" in pagina


def vigente(servicio, flujo="pyme"):
    return yaml.safe_load(servicio.repositorio.version_reglas(flujo).contenido)


def test_publicar_desde_la_app_crea_la_version_siguiente_y_queda_en_el_historial(cliente):
    app, servicio = cliente()
    contenido = vigente(servicio)
    contenido["politica"]["derivar_ratings"] = ["D", "X"]

    respuesta = app.post(
        "/reglas/pyme/publicar", json={"contenido": contenido, "base": 5, "autor": "Ana", "motivo": "D va a analista"}
    )

    assert respuesta.status_code == 200
    assert respuesta.json()["version"] == "pyme.v6"
    historial = app.get("/reglas/pyme/historial").text
    assert "v6" in historial and "Ana" in historial and "D va a analista" in historial
    assert "Rating D · decisión" in historial


def test_publicar_sobre_una_version_vieja_es_un_conflicto(cliente):
    app, servicio = cliente()

    respuesta = app.post(
        "/reglas/pyme/publicar", json={"contenido": vigente(servicio), "base": 2, "autor": "Ana", "motivo": "x"}
    )

    assert respuesta.status_code == 409
    assert "v5" in respuesta.json()["error"]


def test_publicar_algo_invalido_explica_por_que(cliente):
    app, servicio = cliente()
    contenido = vigente(servicio)
    contenido["killers"][0]["condicion"] = "identidad.edad < 18"

    cuerpo = {"contenido": contenido, "base": 5, "autor": "Ana", "motivo": "x"}
    respuesta = app.post("/reglas/pyme/publicar", json=cuerpo)

    assert respuesta.status_code == 422
    assert "identidad.edad no está en el catálogo" in respuesta.json()["error"]


def test_el_borrador_compartido_se_guarda_y_se_descarta(cliente):
    app, servicio = cliente()
    contenido = vigente(servicio)
    contenido["killers"][0]["condicion"] = "a medio escribir and"

    assert app.put("/reglas/pyme/borrador", json={"contenido": contenido, "base": 3}).status_code == 204
    assert servicio.versiones.borrador("pyme").contenido["killers"][0]["condicion"] == "a medio escribir and"
    assert "a medio escribir and" in app.get("/reglas?flujo=pyme").text

    assert app.delete("/reglas/pyme/borrador").status_code == 204
    assert servicio.versiones.borrador("pyme") is None


def test_validar_una_condicion_contra_el_catalogo_del_flujo(cliente):
    respuesta = cliente()[0].post("/reglas/validar", json={"flujo": "monotributista", "condicion": "igj.dada_de_baja"})

    assert respuesta.json() == {
        "ok": False,
        "error": "igj.dada_de_baja no está en el catálogo de Monotributista · Originación.",
        "usa": ["igj.dada_de_baja"],
    }


def test_flujo_inexistente_es_404(cliente):
    assert cliente()[0].get("/reglas?flujo=cooperativa").status_code == 404


def test_caso_inexistente(cliente):
    assert cliente()[0].get("/solicitudes/nada").status_code == 404


def test_formato_argentino():
    assert pesos(1234567.891) == "$ 1.234.568"
    assert pesos(204438.35, 2) == "$ 204.438,35"
    assert porcentaje(0.0439) == "4,39 %"
    assert re.fullmatch(r"—", pesos(None))


# --- agentes ---------------------------------------------------------------

BALANCE = json.dumps(
    {
        "tipo": "balance",
        "campos": {
            "cuit": {"valor": CUIT_PYME, "confianza": 0.99},
            "ventas_anuales": {"valor": "240.000.000", "confianza": 0.93},
        },
        "observaciones": "Expresado en pesos.",
    }
)


def test_alta_con_documento_muestra_lo_extraido(cliente):
    http, servicio = cliente(agente=ClaudeFalso(BALANCE))

    respuesta = alta(http, ventas_anuales="", files={"archivos": ("balance.pdf", b"%PDF-1.4", "application/pdf")})
    caso = http.get(respuesta.headers["location"])

    assert respuesta.status_code == 303
    assert "balance.pdf" in caso.text and "Expresado en pesos." in caso.text
    assert "$ 240.000.000" in caso.text and "93 %" in caso.text
    assert "APROBADO" in caso.text


def test_alta_sin_archivos_sigue_funcionando_con_carga_manual(cliente):
    http, servicio = cliente()

    caso = http.get(alta(http).headers["location"])

    assert "carga manual" in caso.text and "APROBADO" in caso.text


def test_informe_y_chat_desde_el_caso(cliente):
    http, servicio = cliente(agente=ClaudeFalso("RESUMEN\n- Se aprueba con rating A.", "Por el score de bureau."))
    caso_url = alta(http).headers["location"]
    id = caso_url.rsplit("/", 1)[1]
    evaluacion_id = servicio.repositorio.ultima_evaluacion(id).id

    assert "Generar informe" in http.get(caso_url).text
    respuesta = http.post(f"{caso_url}/informe", data={"evaluacion_id": evaluacion_id}, follow_redirects=False)
    assert respuesta.status_code == 303
    http.post(f"{caso_url}/chat", data={"evaluacion_id": evaluacion_id, "pregunta": "¿Qué pesó más?"})

    caso = http.get(caso_url).text
    assert "Se aprueba con rating A." in caso and "Regenerar informe" in caso
    assert "¿Qué pesó más?" in caso and "Por el score de bureau." in caso


def test_agente_no_disponible_muestra_aviso_y_el_veredicto_sigue(cliente):
    http, _ = cliente()  # sin agente configurado
    caso_url = alta(http).headers["location"]
    id = caso_url.rsplit("/", 1)[1]

    caso = http.post(f"{caso_url}/informe", data={"evaluacion_id": 1})

    assert "No se pudo generar el informe" in caso.text and "no hay agente configurado" in caso.text
    assert "APROBADO" in caso.text
    assert id in caso.url.path


def test_informe_de_evaluacion_ajena_es_404(cliente):
    http, servicio = cliente(agente=ClaudeFalso("x"))
    primero = alta(http).headers["location"]
    alta(http, cuit="30500010912")

    otra = servicio.repositorio.bandeja()[0].evaluacion_id
    respuesta = http.post(f"{primero}/informe", data={"evaluacion_id": otra})

    assert respuesta.status_code == 404


def test_reextraer_documentos(cliente):
    from relevo.clientes_claude import AgenteNoDisponible

    http, servicio = cliente(agente=ClaudeFalso(AgenteNoDisponible("sin sesión de Claude Code"), BALANCE))
    caso_url = alta(http, ventas_anuales="", files={"archivos": ("b.pdf", b"%PDF", "application/pdf")}).headers[
        "location"
    ]
    assert "sin sesión de Claude Code" in http.get(caso_url).text

    caso = http.post(f"{caso_url}/documentos/extraer")

    assert "Reevaluá" in caso.text and "$ 240.000.000" in caso.text


def test_el_formulario_pide_la_fecha_de_nacimiento_y_la_guarda(cliente):
    from datetime import date

    http, servicio = cliente()

    assert 'name="fecha_nacimiento"' in http.get("/nueva").text
    respuesta = alta(
        http, cuit=CUIL_MONOTRIBUTISTA, segmento="monotributista", consentimiento="true", fecha_nacimiento="1986-11-11"
    )

    assert respuesta.status_code == 303
    id = respuesta.headers["location"].rsplit("/", 1)[1]
    assert servicio.repositorio.solicitud(id).fecha_nacimiento == date(1986, 11, 11)


def test_fecha_de_nacimiento_invalida_muestra_el_error(cliente):
    respuesta = alta(
        cliente()[0],
        cuit=CUIL_MONOTRIBUTISTA,
        segmento="monotributista",
        consentimiento="true",
        fecha_nacimiento="1850-01-01",
    )

    assert respuesta.status_code == 400
    assert "fecha de nacimiento" in respuesta.text


def test_los_cambios_del_borrador_los_calcula_el_servidor(cliente):
    app, servicio = cliente()
    contenido = vigente(servicio)
    contenido["politica"]["derivar_ratings"] = ["D", "X"]

    respuesta = app.post("/reglas/pyme/cambios", json={"contenido": contenido})

    assert respuesta.json() == {
        "cambios": [{"tipo": "modificada", "que": "Rating D · decisión", "antes": "aprueba", "despues": "deriva"}]
    }


def test_los_cambios_de_un_borrador_que_todavia_no_se_puede_leer_explican_por_que(cliente):
    app, servicio = cliente()
    contenido = vigente(servicio)
    contenido["killers"][0]["condicion"] = "propios.lista_negra or"

    respuesta = app.post("/reglas/pyme/cambios", json={"contenido": contenido})

    assert respuesta.status_code == 422
    assert "incompleta" in respuesta.json()["error"]


def test_desde_la_app_se_actualiza_la_base_del_borrador_y_se_vuelve_a_una_version(cliente):
    app, servicio = cliente()
    app.put("/reglas/pyme/borrador", json={"contenido": vigente(servicio), "base": 2})

    respuesta = app.post("/reglas/pyme/borrador/actualizar-base", follow_redirects=False)
    assert respuesta.status_code == 303
    assert servicio.versiones.borrador("pyme").base == 5

    respuesta = app.post("/reglas/pyme/borrador/desde/1", follow_redirects=False)
    assert respuesta.status_code == 303
    assert servicio.versiones.borrador("pyme").base == 5
    assert "Cargar esta versión en el borrador" in app.get("/reglas/pyme/historial").text


# --- monitoreo -----------------------------------------------------------------


def _con_cartera(http, servicio, defaults: int):
    """30 solicitudes otorgadas con 6 meses de cartera; las primeras ``defaults`` llegan a 90 días."""
    from datetime import date

    from relevo.cartera import CarteraEnMemoria, Desembolso, EstadoMensual, RegistroCartera

    ids = [alta(http).headers["location"].rsplit("/", 1)[1] for _ in range(30)]
    servicio.cartera = CarteraEnMemoria(
        RegistroCartera(
            id,
            True,
            Desembolso(date(2026, 1, 10), 1000.0, 12, 60.0),
            tuple(
                EstadoMensual(date(2026, m, 1), 900.0, 100.0, 90 if i < defaults and m == 6 else 0) for m in range(2, 8)
            ),
        )
        for i, id in enumerate(ids)
    )


def test_monitoreo_sin_cartera_avisa(cliente):
    respuesta = cliente()[0].get("/monitoreo")

    assert respuesta.status_code == 200
    assert "No se pudo leer la cartera: no hay cartera configurada" in respuesta.text
    assert 'class="activo">Monitoreo' in respuesta.text


def test_monitoreo_muestra_el_desvio_y_la_alerta(cliente):
    http, servicio = cliente()
    _con_cartera(http, servicio, defaults=10)

    pagina = http.get("/monitoreo").text

    assert "Por rating" in pagina and "Por cohorte de desembolso" in pagina and "2026-01" in pagina
    assert "El modelo subestima el riesgo" in pagina and "subestima</span>" in pagina
    assert "Preguntar en el chat" in pagina and 'id="chat"' not in pagina


def test_monitoreo_compara_los_modelos_del_split(cliente):
    http, servicio = cliente()
    _con_cartera(http, servicio, defaults=0)
    assert "Por modelo" not in http.get("/monitoreo").text  # un solo modelo: el total ya lo dice
    servicio.repositorio._ejecutar(
        "UPDATE evaluaciones SET modelo = 'control.json' WHERE id IN (SELECT id FROM evaluaciones LIMIT 10)"
    )

    pagina = http.get("/monitoreo").text

    assert 'id="modelos"' in pagina and "control.json" in pagina and "Default 6 m" in pagina


# --- Chat with your data ----------------------------------------------------------


def test_chat_with_your_data_prellena_la_pregunta(cliente):
    pagina = cliente()[0].get("/chat", params={"pregunta": "¿Qué pasa con el C?"}).text

    assert 'class="activo">Chat with your data' in pagina and "¿Qué pasa con el C?</textarea>" in pagina


def test_el_chat_responde_con_el_monitoreo(cliente):
    agente = ClaudeFalso('{"analisis": "monitoreo"}', "El modelo subestima el riesgo.")
    http, servicio = cliente(agente=agente)
    _con_cartera(http, servicio, defaults=10)

    historial = [
        {"rol": "analista", "texto": "Hola"},
        {"rol": "agente", "texto": "Hola.", "plan": {"analisis": "ninguno"}},
    ]
    respuesta = http.post(
        "/chat/preguntar", json={"pregunta": "¿Cómo viene la cartera?", "historial": historial}
    ).json()

    assert respuesta["respuesta"] == "El modelo subestima el riesgo."
    assert respuesta["plan"] == {"analisis": "monitoreo"}
    assert "Monitoreo · cartera hasta" in respuesta["tabla"] and respuesta["borrador"] is None
    plan, explicacion = agente.pedidos
    assert "analista: Hola" in plan["prompt"] and '(pedido: {"analisis": "ninguno"})' in plan["prompt"]
    assert '"default_observado":10' in explicacion["prompt"]
    assert '"por_modelo":[{"modelo":"cendeu-pyme@1.0.0"' in explicacion["prompt"].replace(" ", "")
    assert http.post("/chat/preguntar", json={"pregunta": " "}).status_code == 400


TODOS = ["A", "B", "C", "D", "E", "F", "G", "H", "I", "X"]


def test_el_chat_simula_y_guarda_el_borrador(cliente):
    todos = TODOS
    cambios = [{"op": "poner", "ruta": "politica.rechazar_ratings", "valor": todos}]
    plan = json.dumps({"analisis": "simulacion", "flujo": "pyme", "origen": "cambios", "cambios": cambios})
    http, servicio = cliente(agente=ClaudeFalso(f"Este es el pedido:\n{plan}", "No aprobarías a nadie."))
    alta(http)

    respuesta = http.post("/chat/preguntar", json={"pregunta": "¿Y si rechazo todo?"}).json()

    assert "Simulación · PyME · Originación · pyme.v5 contra la candidata" in respuesta["tabla"]
    assert respuesta["borrador"] == {"flujo": "pyme", "cambios": cambios}
    assert servicio.versiones.borrador("pyme") is None  # simular no guarda nada

    guardado = http.post("/chat/borrador", json=respuesta["borrador"])
    assert guardado.json() == {"url": "/reglas?flujo=pyme"}
    assert servicio.versiones.borrador("pyme").contenido["politica"]["rechazar_ratings"] == todos
    assert servicio.versiones.reglas("pyme").version == 5  # no se publicó

    otra_vez = http.post("/chat/borrador", json=respuesta["borrador"])
    assert otra_vez.status_code == 409 and otra_vez.json()["existe"]
    assert http.post("/chat/borrador", json={**respuesta["borrador"], "reemplazar": True}).status_code == 200


def test_el_chat_dibuja_una_curva(cliente):
    puntos = [
        {"etiqueta": "desde F", "cambios": [{"op": "poner", "ruta": "politica.rechazar_ratings", "valor": TODOS[5:]}]},
        {"etiqueta": "vigente", "cambios": []},
        {"etiqueta": "rechaza todo", "cambios": [{"op": "poner", "ruta": "politica.rechazar_ratings", "valor": TODOS}]},
    ]
    plan = json.dumps({"analisis": "curva", "flujo": "pyme", "puntos": puntos})
    agente = ClaudeFalso(plan, "Rechazar todo no aprueba a nadie.")
    http, _ = cliente(agente=agente)
    alta(http)

    respuesta = http.post("/chat/preguntar", json={"pregunta": "¿Dónde corto?"}).json()

    assert "Curva · PyME · Originación · 3 puntos sobre 1 solicitudes" in respuesta["tabla"]
    assert "<svg" in respuesta["tabla"] and "rechaza todo" in respuesta["tabla"]
    assert respuesta["borrador"] is None
    assert '"etiqueta":"rechazatodo","aprobadas":0' in agente.pedidos[1]["prompt"].replace(" ", "")


def test_el_chat_reintenta_un_cambio_invalido(cliente):
    malo = json.dumps(
        {
            "analisis": "simulacion",
            "flujo": "pyme",
            "cambios": [{"op": "quitar_regla", "seccion": "killers", "id": "nada"}],
        }
    )
    bueno = json.dumps(
        {
            "analisis": "simulacion",
            "flujo": "pyme",
            "cambios": [{"op": "quitar_regla", "seccion": "killers", "id": "lista_negra"}],
        }
    )
    agente = ClaudeFalso(malo, bueno, "Listo.")
    http, _ = cliente(agente=agente)
    alta(http)

    respuesta = http.post("/chat/preguntar", json={"pregunta": "¿Y sin lista negra?"}).json()

    assert "no hay una regla 'nada'" in agente.pedidos[1]["prompt"]
    assert "Killer" in respuesta["tabla"] and "lista_negra" in respuesta["tabla"]


def test_el_chat_sin_agente(cliente):
    respuesta = cliente()[0].post("/chat/preguntar", json={"pregunta": "¿Cómo viene?"})

    assert respuesta.status_code == 503 and "no hay agente configurado" in respuesta.json()["error"]


def test_backoffice_ofrece_los_modelos_del_segmento(cliente):
    pagina = cliente()[0].get("/reglas?flujo=pyme").text

    assert '"archivo": "pyme-prueba.v1.json"' in pagina and '"tipo": "externo"' in pagina
    assert "monotributista-prueba" not in pagina.split("const DATOS")[1].split("\n")[0]
