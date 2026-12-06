#!/usr/bin/env python3
"""Mapa de la arquitectura: docs/arquitectura/arquitectura.json y arquitectura.html.

Junta dos cosas: lo que se mide del código (módulos, imports, líneas, tests, ADRs, versiones de
reglas y modelos) y lo que está curado a mano en este archivo (rol de cada módulo, seams, fuentes,
tablas, API, pantallas, agentes, recorridos). La página lleva el JSON incrustado, así que se abre
sin servidor. Al agregar un módulo hay que sumarlo a MODULOS (si falta, el script falla).

Correr con:

    python3 scripts/generar_arquitectura.py
"""

import ast
import json
import pathlib
import subprocess
import sys

REPO = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent
SRC = REPO / "src/relevo"


def medir():
    mods = {}
    for p in sorted(SRC.rglob("*.py")):
        nombre = "relevo." + ".".join(p.relative_to(SRC).with_suffix("").parts)
        nombre = nombre.removesuffix(".__init__")
        arbol = ast.parse(p.read_text())
        imps = set()
        for n in ast.walk(arbol):
            if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("relevo"):
                base = n.module
                for a in n.names:
                    cand = f"{base}.{a.name}"
                    if (SRC / pathlib.Path(*cand.split(".")[1:])).with_suffix(".py").exists():
                        imps.add(cand)
                    elif base != "relevo":
                        imps.add(base)
        imps.discard(nombre)
        mods[nombre] = {
            "archivo": str(p.relative_to(REPO)),
            "lineas": len(p.read_text().splitlines()),
            "importa": sorted(imps),
        }
    return mods


CAPAS = [
    {
        "id": "entrada",
        "nombre": "Entrada",
        "descripcion": "Composición de la app: API JSON del motor y pantallas Jinja sobre el mismo servicio.",
    },
    {
        "id": "casos_de_uso",
        "nombre": "Casos de uso",
        "descripcion": "Servicio: alta, evaluación, agentes, monitoreo, simulador y versiones de reglas. La app es delgada; la lógica de orquestación vive acá.",
    },
    {
        "id": "productos",
        "nombre": "Productos modulares (ADR 0008)",
        "descripcion": "Lectura de documentos y Chat with your data: se venden por separado; sus fronteras las controla tests/test_fronteras.py.",
    },
    {
        "id": "nucleo",
        "nombre": "Núcleo del motor",
        "descripcion": "motor.evaluar y lo que lo define: reglas, condiciones, dominio. Determinístico, sin I/O.",
    },
    {
        "id": "seams",
        "nombre": "Seams",
        "descripcion": "Las interfaces por donde el núcleo habla con el mundo: Consultor, ClienteClaude, FuenteDeCartera, AlmacenSnapshots.",
    },
    {
        "id": "adapters",
        "nombre": "Adapters de fuente",
        "descripcion": "Cada fuente hace consultar(crudo) y traducir(variables). El crudo se guarda como snapshot.",
    },
    {
        "id": "persistencia",
        "nombre": "Persistencia",
        "descripcion": "SQLite local: solicitudes, evaluaciones, snapshots, documentos, informes, chat, resoluciones y reglas.",
    },
    {
        "id": "offline",
        "nombre": "Offline / herramientas",
        "descripcion": "No son runtime: entrenan modelos, generan cartera sintética, arman la demo real o simulan el servicio del modelo de ML.",
    },
]

MODULOS = {
    "relevo.app": (
        "entrada",
        "Fábrica FastAPI (crear_app): compone api + paginas sobre un Servicio; lee RELEVO_DB, RELEVO_CARTERA y la conexión al modelo de ML.",
        ["crear_app() -> FastAPI"],
        ["0008"],
    ),
    "relevo.api": (
        "entrada",
        "Contrato JSON /api/v1 (esquemas Pydantic). Un cambio incompatible es v2.",
        ["crear_api(servicio) -> APIRouter"],
        ["0008"],
    ),
    "relevo.paginas": (
        "entrada",
        "Pantallas: Histórico, Nueva, Caso, Monitoreo, Chat with your data, Backoffice. Endpoints JSON internos del editor de reglas y del chat.",
        ["crear_paginas(servicio) -> APIRouter"],
        ["0007"],
    ),
    "relevo.presentacion": (
        "entrada",
        "Formato de la pantalla del caso: ficha del solicitante, informe en secciones, traza agrupada en etapas. Funciones puras.",
        ["ficha_solicitante()", "secciones_informe()", "flujo(evaluacion, reglas)"],
        [],
    ),
    "relevo.servicio": (
        "casos_de_uso",
        "Casos de uso: alta (consentimiento Ley 25.326), evaluar con ConsultorReal, precargados, documentos, informe/chat, monitoreo, simulador; implementa DatosDelChat.",
        ["Servicio.alta()", "Servicio.evaluar()", "Servicio.borrar()", "Servicio.monitoreo()", "Servicio.simular()"],
        ["0001", "0007", "0008"],
    ),
    "relevo.versiones_reglas": (
        "casos_de_uso",
        "Versiones inmutables de reglas por flujo en la base; importa la semilla de rules/; borrador compartido con bloqueo optimista.",
        ["reglas(flujo, version)", "publicar(flujo, contenido, autor, motivo, base)", "cambios(flujo, contenido)"],
        ["0007"],
    ),
    "relevo.diff_reglas": (
        "casos_de_uso",
        "Diferencias semánticas entre dos versiones de reglas (no textuales). Vista previa, chequeo de 'sin cambios' e historial.",
        ["diferencias(antes, despues) -> list[Cambio]"],
        ["0007"],
    ),
    "relevo.catalogo": (
        "casos_de_uso",
        "Flujos (config/flujos.yaml) y catálogo de variables que pueden usar sus reglas; valida condiciones.",
        ["flujos()", "flujo_de_originacion(segmento)", "catalogo(flujo)", "validar_condicion(flujo, texto)"],
        ["0007"],
    ),
    "relevo.monitoreo": (
        "casos_de_uso",
        "PD esperada contra default observado, por rating y por modelo; mora temprana; alertas con intervalos Poisson/Wilson. Sin agente.",
        ["calcular(...) -> Informe"],
        ["0001", "0008"],
    ),
    "relevo.simulador": (
        "casos_de_uso",
        "El motor con reglas candidatas sobre los snapshots guardados: nunca consulta fuentes ni escribe. Curvas aprobación-vs-riesgo.",
        ["simular()", "curva()", "aplicar_cambios(contenido, operaciones)"],
        ["0008", "0010"],
    ),
    "relevo.topes_monotributo": (
        "casos_de_uso",
        "Topes de facturación del monotributo por período de vigencia (dato de ARCA, no política).",
        ["vigentes(fecha)", "aviso(hoy)"],
        [],
    ),
    "relevo.lectura_documentos": (
        "productos",
        "Agente documental: archivo → DocumentoExtraido con campos y confianza. No sabe nada del motor.",
        ["extraer_documento(archivo, cliente)", "documento_manual(campos)"],
        ["0001", "0008"],
    ),
    "relevo.chat": (
        "productos",
        "Informe de riesgo y chat sobre un caso. Lee la evaluación; nunca escribe en el motor.",
        ["redactar_informe(evaluacion, cliente)", "responder(evaluacion, historial, pregunta, cliente)"],
        ["0001", "0008"],
    ),
    "relevo.chat_datos": (
        "productos",
        "Chat with your data: interpretar (Plan JSON de un catálogo cerrado) → ejecutar (código determinístico) → explicar.",
        ["responder(pregunta, historial, datos, cliente) -> Respuesta", "planificar()", "ejecutar(plan, datos)"],
        ["0001", "0008"],
    ),
    "relevo.motor": (
        "nucleo",
        "El módulo profundo: killers → derivaciones → scorecard/modelo (PD) → rating → política → veredicto + traza.",
        ["evaluar(solicitud, reglas, consultor) -> Evaluacion"],
        ["0001", "0005", "0006", "0010"],
    ),
    "relevo.reglas": (
        "nucleo",
        "Lee y valida reglas (killers, derivaciones, scorecard, split/sombra, política, capacidad de pago) y los modelos que referencian.",
        ["reglas_desde_dict(datos) -> Reglas", "cargar_reglas()"],
        ["0002", "0007", "0010"],
    ),
    "relevo.condiciones": (
        "nucleo",
        "Lenguaje acotado de condiciones sobre AST con lista blanca. Nunca usa eval.",
        ["Expresion(texto).evaluar(resolver)"],
        ["0002"],
    ),
    "relevo.dominio": (
        "nucleo",
        "Tipos del dominio: Veredicto, Solicitud, Oferta, Paso, Evaluacion (nombres de GLOSSARY.md).",
        ["Solicitud", "Evaluacion", "Veredicto"],
        [],
    ),
    "relevo.identificacion": (
        "nucleo",
        "Validación de CUIT/CUIL (prefijo + dígito verificador módulo 11).",
        ["normalizar()", "tipo_persona()", "es_valido()"],
        [],
    ),
    "relevo.consultor": (
        "seams",
        "Seam Consultor: el motor pide variables por fuente; ResultadoFuente = Disponible | SinAntecedentes | NoDisponible.",
        ["Consultor.variables(fuente)", "Consultor.snapshots()"],
        ["0003", "0006"],
    ),
    "relevo.consultor_real": (
        "seams",
        "Adapter ConsultorReal: gratuitas precargadas en paralelo, pagas a demanda, reintentos, timeout, reutilización de snapshots.",
        ["ConsultorReal(...)", "adapters_por_defecto()"],
        ["0005", "0006"],
    ),
    "relevo.clientes_claude": (
        "seams",
        "Seam ClienteClaude: ClaudeCLI (claude -p), ClaudeAPI, SinAgente. Toda falla es AgenteNoDisponible.",
        ["completar(prompt, archivos, sistema) -> str", "cliente_desde_entorno()"],
        ["0004"],
    ),
    "relevo.cartera": (
        "seams",
        "Seam FuenteDeCartera: conversión, desembolso, pagos y mora de la entidad (solo lectura). CarteraEnArchivos.",
        ["FuenteDeCartera.registros(ids)", "pd_a_horizonte()"],
        ["0008"],
    ),
    "relevo.fuentes": (
        "adapters",
        "Protocolo AdapterFuente, Variable, FuenteCaida y get_json.",
        ["AdapterFuente.consultar()", "AdapterFuente.traducir()"],
        ["0003"],
    ),
    "relevo.fuentes.cendeu": (
        "adapters",
        "Central de Deudores (BCRA) y cheques rechazados: dos fuentes, cada endpoint con su 404.",
        ["Cendeu", "Cheques"],
        ["0003"],
    ),
    "relevo.fuentes.badlar": (
        "adapters",
        "BADLAR (BCRA estadísticas v4, variable 7). Global; si cae usa el último valor.",
        ["Badlar"],
        [],
    ),
    "relevo.fuentes.arca": (
        "adapters",
        "Padrón público de ARCA desde snapshot SQLite (condición tributaria, monotributo, topes).",
        ["Arca", "armar_snapshot(zip, destino)"],
        [],
    ),
    "relevo.fuentes.igj": (
        "adapters",
        "IGJ (sociedades de CABA) desde snapshot SQLite; antigüedad aproximada.",
        ["Igj", "armar_snapshot(zip, destino)"],
        [],
    ),
    "relevo.fuentes.identidad": (
        "adapters",
        "Edad: padrón de nacimientos o fecha declarada.",
        ["IdentidadPorFecha"],
        [],
    ),
    "relevo.fuentes.nacimientos": (
        "adapters",
        "Snapshot de fechas de nacimiento del padrón BCRA (datos personales, fuera de git).",
        ["buscar(ruta, cuil)", "armar_snapshot()"],
        [],
    ),
    "relevo.fuentes.documentos": (
        "adapters",
        "Traduce DocumentoExtraido a variables del motor por segmento (VARIABLES_POR_SEGMENTO).",
        ["Documentos", "variables_documentos()"],
        ["0001"],
    ),
    "relevo.fuentes.juguete": (
        "adapters",
        "Fuentes de juguete: bureau (paga), propios (lista negra), identidad tipo RENAPER.",
        ["Bureau", "Propios", "Identidad"],
        ["0005"],
    ),
    "relevo.fuentes.modelo_ml": (
        "adapters",
        "Modelo de ML externo (POST /v1/pd): decide, split y sombra. Verifica metadata y exclusión de CUIT reservados.",
        ["ModeloML", "ConexionModelo", "verificar()"],
        ["0009", "0010"],
    ),
    "relevo.repositorio": (
        "persistencia",
        "SQLite: solicitudes, evaluaciones inmutables, snapshots, documentos, informes, chat, resoluciones, reglas. AlmacenSqlite implementa AlmacenSnapshots.",
        ["Repositorio", "AlmacenSqlite"],
        ["0007"],
    ),
    "relevo.sintetico": (
        "offline",
        "Cartera sintética y entrenamiento del scorecard (WoE → logística → puntos). Escribe modelos/*.json.",
        ["python -m relevo.sintetico <segmento> --version N"],
        [],
    ),
    "relevo.sintetico_cartera": (
        "offline",
        "Inventa conversión, desembolso, pagos y mora de las otorgadas, con desvío plantado en el rating C.",
        ["python -m relevo.sintetico_cartera --hasta AAAA-MM-DD"],
        ["0008"],
    ),
    "relevo.demo_real": (
        "offline",
        "Base de demo con solicitantes y mora reales de la Central (bucket S3, duckdb), sobre CUIT reservados.",
        ["python -m relevo.demo_real"],
        ["0009"],
    ),
    "relevo.modelo_prueba": (
        "offline",
        "Servidor FastAPI de prueba que cumple el contrato del modelo de ML con una PD falsa.",
        ["python -m relevo.modelo_prueba --puerto 8100"],
        ["0010"],
    ),
    "relevo.reservados": (
        "offline",
        "Regla de CUIT reservados para la demo (md5 % 100 < 5), compartida con los modelos de ML.",
        ["es_reservado(cuit)", "sql_reservado()"],
        ["0009"],
    ),
}

SEAMS = [
    {
        "id": "Consultor",
        "modulo": "relevo.consultor",
        "interface": "variables(fuente) -> Disponible | SinAntecedentes | NoDisponible; snapshots() -> list[Snapshot]",
        "adapters": [
            {"nombre": "ConsultorReal", "uso": "producción"},
            {"nombre": "ConsultorDeSnapshots", "uso": "simulador: relee lo guardado, nunca consulta"},
            {"nombre": "ConsultorFalso", "uso": "tests del motor"},
        ],
    },
    {
        "id": "AdapterFuente",
        "modulo": "relevo.fuentes",
        "interface": "consultar(identificacion) -> crudo; traducir(crudo) -> ResultadoFuente; variables",
        "adapters": [
            {"nombre": n, "uso": "fuente"}
            for n in [
                "Cendeu",
                "Cheques",
                "Badlar",
                "Arca",
                "Igj",
                "IdentidadPorFecha",
                "Documentos",
                "Propios",
                "Bureau",
                "ModeloML",
            ]
        ],
    },
    {
        "id": "AlmacenSnapshots",
        "modulo": "relevo.consultor_real",
        "interface": "ultimo(fuente, solicitud_id, dias) -> Snapshot | None",
        "adapters": [
            {"nombre": "AlmacenSqlite", "uso": "producción (tabla snapshots)"},
            {"nombre": "AlmacenEnMemoria", "uso": "tests"},
        ],
    },
    {
        "id": "ClienteClaude",
        "modulo": "relevo.clientes_claude",
        "interface": "completar(prompt, archivos=(), sistema=None) -> str",
        "adapters": [
            {"nombre": "ClaudeCLI", "uso": "default: claude -p --safe-mode (ADR 0004)"},
            {"nombre": "ClaudeAPI", "uso": "SDK Anthropic, extra [api]"},
            {"nombre": "SinAgente", "uso": "RELEVO_AGENTE=ninguno"},
            {"nombre": "ClaudeFalso", "uso": "tests"},
        ],
    },
    {
        "id": "FuenteDeCartera",
        "modulo": "relevo.cartera",
        "interface": "registros(solicitud_ids=None) -> list[RegistroCartera]",
        "adapters": [
            {"nombre": "CarteraEnArchivos", "uso": "3 CSV en RELEVO_CARTERA"},
            {"nombre": "CarteraEnMemoria", "uso": "tests"},
        ],
    },
    {
        "id": "DatosDelChat",
        "modulo": "relevo.chat_datos",
        "interface": "flujos(), monitoreo(), simular(), curva(), evaluaciones(), contexto_reglas()",
        "adapters": [{"nombre": "Servicio", "uso": "la capa de composición lo implementa"}],
    },
]

FUENTES = [
    {
        "id": "solicitud",
        "tipo": "pseudo-fuente interna",
        "costo": "sin costo",
        "origen": "el alta; la resuelve el propio motor",
        "variables": ["cuit_valido", "tipo_persona", "monto", "plazo_meses"],
        "flujos": ["pyme", "monotributista"],
        "adapter": None,
    },
    {
        "id": "cendeu",
        "tipo": "externa (API)",
        "costo": "gratuita",
        "origen": "API pública BCRA, Central de Deudores (/Deudas + /Historicas); 404 = sin antecedentes",
        "variables": [
            "peor_situacion_12m",
            "deuda_irregular_12m",
            "proporcion_irregular_12m",
            "entidades_con_deuda",
            "deuda_total",
            "en_proceso_judicial",
            "identificacion_rechazada",
        ],
        "flujos": ["pyme", "monotributista"],
        "adapter": "relevo.fuentes.cendeu",
    },
    {
        "id": "cheques",
        "tipo": "externa (API)",
        "costo": "gratuita",
        "origen": "API BCRA, cheques rechazados",
        "variables": ["rechazados_impagos"],
        "flujos": ["pyme", "monotributista"],
        "adapter": "relevo.fuentes.cendeu",
    },
    {
        "id": "badlar",
        "tipo": "externa (API), global",
        "costo": "gratuita",
        "origen": "API Estadísticas v4 BCRA; si cae, último valor guardado (desactualizada)",
        "variables": ["tasa"],
        "flujos": ["pyme", "monotributista"],
        "adapter": "relevo.fuentes.badlar",
    },
    {
        "id": "arca",
        "tipo": "pública, snapshot local",
        "costo": "gratuita",
        "origen": "padrón ARCA → data/arca.sqlite",
        "variables": [
            "inscripcion_vigente",
            "categoria_monotributo",
            "ganancias",
            "iva",
            "empleador",
            "tope_facturacion",
            "fecha_padron",
        ],
        "flujos": ["pyme", "monotributista"],
        "adapter": "relevo.fuentes.arca",
    },
    {
        "id": "igj",
        "tipo": "pública, snapshot local",
        "costo": "gratuita",
        "origen": "datos.jus.gob.ar → data/igj.sqlite (solo CABA)",
        "variables": ["dada_de_baja", "antiguedad_anios"],
        "flujos": ["pyme"],
        "adapter": "relevo.fuentes.igj",
    },
    {
        "id": "identidad",
        "tipo": "interna",
        "costo": "gratuita",
        "origen": "data/nacimientos.sqlite o fecha declarada; RENAPER a futuro",
        "variables": ["edad", "validada", "origen", "coincide_declarada"],
        "flujos": ["monotributista"],
        "adapter": "relevo.fuentes.identidad",
    },
    {
        "id": "propios",
        "tipo": "interna (juguete)",
        "costo": "gratuita",
        "origen": "config/juguete.yaml",
        "variables": ["lista_negra", "creditos_previos"],
        "flujos": ["pyme", "monotributista"],
        "adapter": "relevo.fuentes.juguete",
    },
    {
        "id": "documentos",
        "tipo": "interna (agente IA)",
        "costo": "gratuita (+ costo del modelo)",
        "origen": "PDFs leídos por el agente documental, o carga manual",
        "variables": ["ventas_anuales", "antiguedad_actividad_anios", "confianza_minima", "cuit_coincide"],
        "flujos": ["pyme", "monotributista"],
        "adapter": "relevo.fuentes.documentos",
    },
    {
        "id": "bureau",
        "tipo": "externa (juguete)",
        "costo": "paga",
        "origen": "bureau comercial; se reutiliza 30 días por solicitud",
        "variables": ["score"],
        "flujos": ["pyme", "monotributista"],
        "adapter": "relevo.fuentes.juguete",
    },
    {
        "id": "modelo_ml",
        "tipo": "externa (servicio propio)",
        "costo": "gratuita",
        "origen": "RELEVO_MODELO_URL, POST /v1/pd (docs/contrato-modelo-ml.md)",
        "variables": ["pd", "rating", "periodo_datos"],
        "flujos": ["pyme", "monotributista"],
        "adapter": "relevo.fuentes.modelo_ml",
    },
]

ETAPAS_MOTOR = [
    {
        "orden": 1,
        "nombre": "Killers",
        "descripcion": "En el orden del YAML, de lo más barato a lo más caro. El primero que salta rechaza y corta, sin pedir más fuentes.",
    },
    {
        "orden": 2,
        "nombre": "Derivaciones",
        "descripcion": "No cortan: marcan la evaluación para un analista. Un rechazo posterior gana.",
    },
    {
        "orden": 3,
        "nombre": "Scorecard / modelo de ML",
        "descripcion": "Puntos → PD → rating, o PD y rating del modelo externo. Split (control 10 %) y modelos en sombra (ADR 0010).",
    },
    {
        "orden": 4,
        "nombre": "Política",
        "descripcion": "Decisión por rating (y por modelo), tasa = BADLAR + spread, plazo, monto por capacidad de pago, cuota francesa, monto mínimo.",
    },
    {
        "orden": 5,
        "nombre": "Veredicto",
        "descripcion": "RECHAZADO > DERIVAR > APROBADO. La traza guarda cada paso y las fuentes no consultadas.",
    },
]

TABLAS = [
    {
        "nombre": "solicitudes",
        "pk": ["id"],
        "columnas": [
            "id",
            "cuit",
            "segmento",
            "monto",
            "plazo_meses",
            "documentos",
            "origen",
            "consentimiento",
            "creada_en",
            "fecha_nacimiento",
        ],
        "fk": [],
    },
    {
        "nombre": "evaluaciones",
        "pk": ["id"],
        "columnas": [
            "id",
            "solicitud_id",
            "creada_en",
            "version_reglas",
            "veredicto",
            "motivos",
            "puntos",
            "pd",
            "rating",
            "horizonte_meses",
            "modelo",
            "oferta",
            "traza",
            "fuentes_no_consultadas",
            "denominacion",
        ],
        "fk": [{"columna": "solicitud_id", "tabla": "solicitudes"}],
    },
    {
        "nombre": "snapshots",
        "pk": ["id"],
        "columnas": [
            "id",
            "evaluacion_id",
            "solicitud_id",
            "orden",
            "fuente",
            "consultado_en",
            "crudo",
            "resultado",
            "tipo_resultado",
            "origen",
            "intentos",
            "nota",
        ],
        "fk": [{"columna": "evaluacion_id", "tabla": "evaluaciones"}],
    },
    {
        "nombre": "documentos",
        "pk": ["id"],
        "columnas": ["id", "solicitud_id", "archivo", "ruta", "extraido", "error", "creado_en"],
        "fk": [{"columna": "solicitud_id", "tabla": "solicitudes"}],
    },
    {
        "nombre": "informes",
        "pk": ["evaluacion_id"],
        "columnas": ["evaluacion_id", "texto", "creado_en"],
        "fk": [{"columna": "evaluacion_id", "tabla": "evaluaciones"}],
    },
    {
        "nombre": "chat",
        "pk": ["id"],
        "columnas": ["id", "evaluacion_id", "rol", "texto", "creado_en"],
        "fk": [{"columna": "evaluacion_id", "tabla": "evaluaciones"}],
    },
    {
        "nombre": "resoluciones",
        "pk": ["id"],
        "columnas": ["id", "evaluacion_id", "decision", "motivo", "analista", "creada_en"],
        "fk": [{"columna": "evaluacion_id", "tabla": "evaluaciones"}],
    },
    {
        "nombre": "versiones_reglas",
        "pk": ["flujo", "version"],
        "columnas": ["flujo", "version", "contenido", "autor", "motivo", "base", "publicada_en"],
        "fk": [],
        "nota": "evaluaciones.version_reglas guarda 'flujo.vN' como texto (sin FK)",
    },
    {
        "nombre": "borradores_reglas",
        "pk": ["flujo"],
        "columnas": ["flujo", "contenido", "base", "actualizado_en"],
        "fk": [],
        "nota": "uno por flujo, compartido; base = versión vigente de la que parte",
    },
]

API = [
    {"metodo": "POST", "ruta": "/api/v1/evaluaciones", "descripcion": "Alta de una solicitud + evaluación en vivo"},
    {"metodo": "GET", "ruta": "/api/v1/evaluaciones/{id}", "descripcion": "Una evaluación guardada"},
    {
        "metodo": "GET",
        "ruta": "/api/v1/solicitudes/{id}/evaluaciones",
        "descripcion": "Historial de evaluaciones de una solicitud",
    },
    {
        "metodo": "POST",
        "ruta": "/api/v1/solicitudes/{id}/evaluaciones",
        "descripcion": "Reevaluar con las reglas vigentes",
    },
    {
        "metodo": "GET",
        "ruta": "/api/v1/reglas/{flujo}",
        "descripcion": "Reglas publicadas, ratings del modelo y catálogo de variables",
    },
]

PANTALLAS = [
    {
        "ruta": "/",
        "plantilla": "historico.html",
        "nombre": "Histórico",
        "descripcion": "Últimas 20 solicitudes, búsqueda por CUIT/denominación/id, evaluar pendientes",
    },
    {
        "ruta": "/nueva",
        "plantilla": "nueva.html",
        "nombre": "Nueva solicitud",
        "descripcion": "Alta con documentos (agente documental) o carga manual",
    },
    {
        "ruta": "/solicitudes/{id}",
        "plantilla": "caso.html",
        "nombre": "Caso",
        "descripcion": "Ficha, flujo/traza, oferta, informe del agente, chat, resolución del analista, reevaluar, borrar",
    },
    {
        "ruta": "/monitoreo",
        "plantilla": "monitoreo.html",
        "nombre": "Monitoreo",
        "descripcion": "PD esperada vs. default observado, por rating y por modelo, alertas",
    },
    {
        "ruta": "/chat",
        "plantilla": "chat.html",
        "nombre": "Chat with your data",
        "descripcion": "Preguntas sobre la base: monitoreo, simulación, curvas; guarda cambios como borrador",
    },
    {
        "ruta": "/reglas",
        "plantilla": "reglas.html",
        "nombre": "Backoffice",
        "descripcion": "Editor de reglas por flujo: validar, borrador, vista previa de cambios, publicar",
    },
    {
        "ruta": "/reglas/{flujo}/historial",
        "plantilla": "historial_reglas.html",
        "nombre": "Historial de reglas",
        "descripcion": "Versiones publicadas con autor, motivo y cambios",
    },
]

ENDPOINTS_INTERNOS = [
    "POST /solicitudes",
    "POST /evaluar-pendientes",
    "POST /solicitudes/{id}/evaluar",
    "POST /solicitudes/{id}/borrar",
    "POST /solicitudes/{id}/documentos/extraer",
    "POST /solicitudes/{id}/informe",
    "POST /solicitudes/{id}/chat",
    "POST /solicitudes/{id}/resolucion",
    "POST /chat/preguntar",
    "POST /chat/borrador",
    "POST /reglas/validar",
    "PUT /reglas/{flujo}/borrador",
    "DELETE /reglas/{flujo}/borrador",
    "POST /reglas/{flujo}/borrador/actualizar-base",
    "POST /reglas/{flujo}/borrador/desde/{version}",
    "POST /reglas/{flujo}/cambios",
    "POST /reglas/{flujo}/publicar",
]

AGENTES = [
    {
        "id": "documental",
        "modulo": "relevo.lectura_documentos",
        "entrada": "PDF/imagen/txt del alta",
        "salida": "DocumentoExtraido: tipo (constancia_arca, balance, otro) + campos con confianza",
        "garantias": "El código valida y normaliza cada campo; inválido → sin dato con confianza 0. La antigüedad se calcula en código.",
        "evals": "evals/lector_documentos (32 documentos, línea base Haiku)",
    },
    {
        "id": "informe",
        "modulo": "relevo.chat",
        "entrada": "Evaluación como JSON (traza, variables traducidas, oferta), sin crudos",
        "salida": "Informe de riesgo en secciones",
        "garantias": "A pedido, nunca al evaluar; no toca el veredicto.",
    },
    {
        "id": "chat_caso",
        "modulo": "relevo.chat",
        "entrada": "Evaluación + historial + pregunta",
        "salida": "Respuesta del agente (se guarda solo si hubo respuesta)",
        "garantias": "Explica, no decide (ADR 0001).",
    },
    {
        "id": "chat_datos",
        "modulo": "relevo.chat_datos",
        "entrada": "Pregunta sobre toda la base",
        "salida": "Plan JSON (monitoreo | simulacion | curva | evaluaciones | ninguno) → resultado determinístico → explicación",
        "garantias": "El agente nunca hace cuentas ni publica reglas: a lo sumo propone un borrador.",
    },
]

CONFIG = {
    "archivos": [
        {
            "ruta": "config/flujos.yaml",
            "que": "Flujos (segmento + tipo) y fuentes que consulta cada uno → catálogo de variables",
        },
        {"ruta": "config/fuentes.yaml", "que": "Costo, timeout, reintentos, reutilización y alcance de cada fuente"},
        {"ruta": "config/juguete.yaml", "que": "Datos de las fuentes de juguete (bureau, propios, caídas simuladas)"},
        {"ruta": "config/topes_monotributo.yaml", "que": "Topes de facturación por categoría y período de vigencia"},
        {"ruta": "config/politica_spreads.yaml", "que": "Spreads de la política (scripts/calcular_spreads.py)"},
        {"ruta": "config/casos_precargados.yaml", "que": "Casos de la bandeja de la demo (empresas públicas)"},
        {
            "ruta": "rules/<flujo>.vN.yaml",
            "que": "Semilla de reglas; se importan a versiones_reglas al arrancar sin pisar",
        },
        {
            "ruta": "modelos/*.json",
            "que": "Scorecards (puntos, ratings, topes de PD, métricas) y descriptores de modelos externos",
        },
    ],
    "entorno": [
        {"variable": "RELEVO_DB", "que": "Base SQLite (default data/relevo.sqlite)"},
        {"variable": "RELEVO_CARTERA", "que": "Directorio de la cartera de la entidad (default data/cartera/)"},
        {"variable": "RELEVO_AGENTE", "que": "cli (default) | api | ninguno"},
        {"variable": "RELEVO_MODELO", "que": "Modelo de los agentes (default claude-haiku-5-5)"},
        {"variable": "ANTHROPIC_API_KEY", "que": "Solo con RELEVO_AGENTE=api"},
        {"variable": "RELEVO_MODELO_URL / RELEVO_MODELO_TOKEN", "que": "Servicio del modelo de ML (ADR 0010)"},
        {
            "variable": "RELEVO_S3_BUCKET / RELEVO_S3_PREFIJO / RELEVO_AWS_PERFIL",
            "que": "Sincronización de data/ con S3 (scripts/datos_s3.sh)",
        },
        {"variable": "RELEVO_EN_VIVO", "que": "Habilita tests contra la API real del BCRA"},
    ],
}

DATOS_LOCALES = [
    {"ruta": "data/relevo.sqlite", "que": "Base de trabajo (no se sincroniza)"},
    {"ruta": "data/arca.sqlite", "que": "Snapshot del padrón ARCA (~300 MB)"},
    {"ruta": "data/igj.sqlite", "que": "Snapshot IGJ"},
    {"ruta": "data/nacimientos.sqlite", "que": "Fechas de nacimiento (datos personales, no se sincroniza)"},
    {"ruta": "data/cartera/", "que": "conversiones.csv, desembolsos.csv, estados.csv"},
    {"ruta": "data/documentos/<solicitud>/", "que": "Archivos subidos; se borran con la solicitud"},
    {"ruta": "data/demo.sqlite + data/demo/", "que": "Demo con datos reales (no se sincroniza)"},
    {"ruta": "s3://relevo-motor-scoring/data/", "que": "Bucket privado para compartir data/"},
]

PROCESOS = [
    {
        "nombre": "relevo",
        "puerto": 8000,
        "comando": "uvicorn relevo.app:crear_app --factory --reload",
        "nota": "App principal",
    },
    {
        "nombre": "relevo-demo",
        "puerto": 8001,
        "comando": "RELEVO_DB=data/demo.sqlite RELEVO_CARTERA=data/demo/cartera uvicorn ...",
        "nota": "Demo con mora real",
    },
    {
        "nombre": "modelo-prueba",
        "puerto": 8100,
        "comando": "python -m relevo.modelo_prueba --puerto 8100",
        "nota": "Servicio falso del contrato de ML",
    },
    {
        "nombre": "relevo-ml",
        "puerto": 8002,
        "comando": "RELEVO_MODELO_URL=http://127.0.0.1:8100 uvicorn ...",
        "nota": "App conectada al modelo de prueba",
    },
]

FLUJOS_DE_DATOS = [
    {
        "nombre": "Alta y evaluación",
        "pasos": [
            "paginas POST /solicitudes o api POST /api/v1/evaluaciones",
            "servicio.alta: valida CUIT, exige consentimiento si es persona humana, guarda la solicitud",
            "lectura_documentos.extraer_documento (agente documental vía ClienteClaude) → tabla documentos",
            "servicio.evaluar: versiones_reglas.reglas(flujo de originación) + ConsultorReal(adapters, AlmacenSqlite)",
            "ConsultorReal precarga gratuitas en paralelo; las pagas solo si una regla las pide",
            "motor.evaluar: killers → derivaciones → scorecard/modelo → política → veredicto + traza",
            "repositorio guarda evaluación + snapshots (crudo + resultado) → reproducible",
        ],
    },
    {
        "nombre": "Informe y chat del caso",
        "pasos": [
            "Botón en la pantalla del caso → servicio",
            "chat.redactar_informe / chat.responder con la evaluación como JSON",
            "repositorio guarda informe o turnos de chat atados a la evaluación",
        ],
    },
    {
        "nombre": "Chat with your data",
        "pasos": [
            "POST /chat/preguntar → chat_datos.responder",
            "Interpretar: el agente devuelve un Plan JSON de un catálogo cerrado",
            "Ejecutar: monitoreo.calcular / simulador.simular / simulador.curva / resumen (determinístico)",
            "Explicar: el agente explica el resultado; la pantalla dibuja tablas desde los datos",
            "Opcional: POST /chat/borrador guarda los cambios propuestos como borrador de reglas",
        ],
    },
    {
        "nombre": "Edición y publicación de reglas",
        "pasos": [
            "Backoffice /reglas: editar borrador (PUT), validar condiciones contra el catálogo",
            "POST /reglas/{flujo}/cambios → diff_reglas.diferencias contra la vigente",
            "POST /reglas/{flujo}/publicar → versiones_reglas.publicar (bloqueo optimista sobre base) → vN+1 vigente",
        ],
    },
    {
        "nombre": "Monitoreo",
        "pasos": [
            "repositorio: otorgadas (APROBADO, o DERIVAR resuelta 'aprobar', con oferta)",
            "FuenteDeCartera (CarteraEnArchivos) por id de solicitud",
            "monitoreo.calcular: PD esperada al horizonte vs. default observado, mora temprana, alertas",
        ],
    },
]

FRONTERAS = [
    "lectura_documentos solo importa relevo.clientes_claude (no conoce el motor).",
    "A chat y chat_datos solo los importa servicio (la capa de composición).",
    "El motor no importa repositorio, servicio, fuentes ni agentes: solo dominio, reglas, condiciones, consultor e identificacion.",
    "Los agentes nunca deciden: si fallan (AgenteNoDisponible), el veredicto sale igual (ADR 0001).",
]

ADRS = []
for p in sorted((REPO / "docs/adr").glob("*.md")):
    titulo = next(linea[2:].strip() for linea in p.read_text().splitlines() if linea.startswith("# "))
    ADRS.append({"id": p.name[:4], "titulo": titulo, "archivo": str(p.relative_to(REPO))})


def reglas_y_modelos():
    reglas = {}
    for p in sorted((REPO / "rules").glob("*.yaml")):
        flujo, v = p.stem.split(".v")
        resumen = next(
            (linea.lstrip("# ").strip() for linea in p.read_text().splitlines() if linea.startswith("#")), ""
        )
        reglas.setdefault(flujo, []).append(
            {"version": int(v), "archivo": str(p.relative_to(REPO)), "resumen": resumen}
        )
    for lst in reglas.values():
        lst.sort(key=lambda r: r["version"])
    modelos = []
    for p in sorted((REPO / "modelos").glob("*.json")):
        d = json.loads(p.read_text())
        m = {
            "archivo": str(p.relative_to(REPO)),
            "tipo": d.get("tipo", "scorecard"),
            "version": d.get("version"),
            "horizonte_meses": d.get("horizonte_meses", 12),
            "provisional": bool(d.get("provisional", False)),
        }
        met = d.get("metricas") or {}
        if "auc" in met:
            m["auc"] = round(met["auc"], 3)
            m["ks"] = round(met["ks"], 3)
        modelos.append(m)
    return reglas, modelos


def main():
    medidos = medir()
    modulos = []
    for nombre, info in medidos.items():
        if nombre == "relevo":
            continue
        if nombre not in MODULOS:
            sys.exit(
                f"Falta {nombre} en MODULOS de scripts/generar_arquitectura.py: agregale capa, rol, interface y ADRs."
            )
        capa, rol, interface, adrs = MODULOS[nombre]
        modulos.append(
            {
                "id": nombre,
                "corto": nombre.removeprefix("relevo."),
                "archivo": info["archivo"],
                "capa": capa,
                "lineas": info["lineas"],
                "rol": rol,
                "interface": interface,
                "adrs": adrs,
                "importa": [i for i in info["importa"] if i in medidos and i != "relevo"],
            }
        )
    usados = {}
    for m in modulos:
        for i in m["importa"]:
            usados.setdefault(i, []).append(m["id"])
    for m in modulos:
        m["importado_por"] = sorted(usados.get(m["id"], []))
    reglas, modelos = reglas_y_modelos()
    commit = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    tests = sum(t.read_text().count("\ndef test") for t in (REPO / "tests").glob("test_*.py"))
    datos = {
        "meta": {
            "nombre": "Relevo AI — Motor de decisión de riesgo",
            "descripcion": "Motor de decisión de crédito para PyMEs y monotributistas: inputs → killers → probabilidad de default → política → veredicto. Los agentes de IA leen documentos y explican; nunca deciden.",
            "commit": commit,
            "stack": [
                "Python 3.12",
                "FastAPI + Jinja",
                "SQLite",
                "httpx",
                "PyYAML",
                "Claude (claude -p o SDK Anthropic, Haiku)",
                "pandas/scikit-learn (offline)",
                "duckdb (demo)",
            ],
            "metricas": {
                "modulos": len(modulos),
                "lineas_src": sum(m["lineas"] for m in modulos),
                "tests": tests,
                "adrs": len(ADRS),
                "fuentes": len(FUENTES),
                "tablas": len(TABLAS),
            },
            "ci": ".github/workflows/ci.yml: ruff check, ruff format --check y pytest en cada PR y push a main",
        },
        "capas": CAPAS,
        "modulos": modulos,
        "seams": SEAMS,
        "fronteras": FRONTERAS,
        "motor": {
            "interface": "evaluar(solicitud, reglas, consultor) -> Evaluacion",
            "invariantes": [
                "Determinístico: misma solicitud + mismas reglas + mismos snapshots → misma evaluación.",
                "No lanza excepciones por fallas de fuentes: todo termina en veredicto y traza.",
                "Nunca pide una fuente si la evaluación ya se decidió.",
            ],
            "etapas": ETAPAS_MOTOR,
            "datos_faltantes": {
                "sin_dato": "fuente sin antecedentes o variable null → la regla no salta; scorecard usa puntos sin_dato",
                "no_evaluable": "fuente no disponible, variable ausente o tipo inesperado → si_no_disponible de la regla (continuar | derivar | rechazar)",
            },
        },
        "flujos": [
            {
                "id": "pyme",
                "nombre": "PyME · Originación",
                "segmento": "pyme",
                "fuentes": [
                    "cendeu",
                    "cheques",
                    "arca",
                    "igj",
                    "propios",
                    "bureau",
                    "badlar",
                    "documentos",
                    "modelo_ml",
                ],
            },
            {
                "id": "monotributista",
                "nombre": "Monotributista · Originación",
                "segmento": "monotributista",
                "fuentes": [
                    "cendeu",
                    "cheques",
                    "arca",
                    "identidad",
                    "propios",
                    "bureau",
                    "badlar",
                    "documentos",
                    "modelo_ml",
                ],
            },
        ],
        "fuentes": FUENTES,
        "reglas": reglas,
        "modelos": modelos,
        "base_de_datos": {
            "motor": "SQLite",
            "archivo": "data/relevo.sqlite (RELEVO_DB)",
            "tablas": TABLAS,
            "notas": [
                "Todas las FK son ON DELETE CASCADE.",
                "Una evaluación es inmutable: reevaluar agrega una fila.",
                "traza, motivos, oferta, crudo y resultado son JSON en texto.",
            ],
        },
        "api": API,
        "pantallas": PANTALLAS,
        "endpoints_internos": ENDPOINTS_INTERNOS,
        "agentes": AGENTES,
        "flujos_de_datos": FLUJOS_DE_DATOS,
        "configuracion": CONFIG,
        "datos_locales": DATOS_LOCALES,
        "procesos": PROCESOS,
        "adrs": ADRS,
        "documentacion": [
            "README.md",
            "GLOSSARY.md",
            "docs/diseno-modulos.md",
            "docs/motor-flujo.md",
            "docs/der.md",
            "docs/contrato-modelo-ml.md",
            "docs/acuerdos-demo-v1.md",
        ],
    }
    destino = REPO / "docs/arquitectura"
    destino.mkdir(exist_ok=True)
    (destino / "arquitectura.json").write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n")
    plantilla = (pathlib.Path(__file__).resolve().parent / "arquitectura_plantilla.html").read_text()
    incrustado = json.dumps(datos, ensure_ascii=False).replace("</", "<\\/")
    (destino / "arquitectura.html").write_text(plantilla.replace("__DATOS__", incrustado))
    print(f"docs/arquitectura/ actualizado: {datos['meta']['metricas']}")


main()
