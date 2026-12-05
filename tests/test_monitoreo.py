"""Monitoreo: PD esperada contra default observado, mora temprana y alertas."""

import math
from datetime import date, datetime

import pytest
from test_sintetico_cartera import PD_POR_RATING, _oferta

from conftest import BASE_PYME, armar_consultor, solicitud_pyme
from relevo import sintetico_cartera
from relevo.cartera import Desembolso, EstadoMensual, RegistroCartera
from relevo.dominio import Veredicto
from relevo.monitoreo import calcular, intervalo_poisson
from relevo.motor import evaluar
from relevo.repositorio import Otorgada, Repositorio


def _otorgada(id: str, rating: str = "B", pd: float = 0.04, segmento: str = "pyme") -> Otorgada:
    return Otorgada(id, segmento, datetime(2026, 1, 5), "pyme.v3", rating, pd)


def _registro(
    id: str, meses: int, mora: dict[int, int] | None = None, desde: date = date(2026, 1, 1)
) -> RegistroCartera:
    mora = mora or {}
    estados = tuple(
        EstadoMensual(
            date(desde.year + (desde.month + i) // 12, (desde.month + i) % 12 + 1, 1), 1000.0, 100.0, mora.get(i + 1, 0)
        )
        for i in range(meses)
    )
    return RegistroCartera(id, True, Desembolso(desde, 1200.0, 12, 60.0), estados)


def test_cada_credito_aporta_la_pd_a_su_horizonte():
    informe = calcular([_otorgada("a", pd=0.12)], [_registro("a", 6)])

    assert informe.total.esperados == pytest.approx(1 - 0.88**0.5)
    assert informe.total.observados == 0


def test_los_creditos_muy_nuevos_no_entran_en_el_default():
    informe = calcular([_otorgada("a"), _otorgada("b")], [_registro("a", 2), _registro("b", 3)])

    assert informe.total.creditos == 1  # solo b llega a MESES_MINIMOS


def test_default_es_90_dias_en_los_primeros_12_meses():
    otorgadas = [_otorgada(i) for i in "abc"]
    registros = [
        _registro("a", 6, {4: 90}),
        _registro("b", 14, {13: 120}),  # después del horizonte: no cuenta
        _registro("c", 6, {2: 60}),
    ]

    assert calcular(otorgadas, registros).total.observados == 1


def test_embudo_y_registros_ajenos():
    otorgadas = [_otorgada("a"), _otorgada("b"), _otorgada("c")]
    registros = [
        _registro("a", 4),
        RegistroCartera("b", convertida=False),
        _registro("ajena", 4),  # la entidad informa algo que no es una otorgada: se ignora
    ]

    informe = calcular(otorgadas, registros)

    assert (informe.embudo.otorgadas, informe.embudo.informadas) == (3, 2)
    assert (informe.embudo.convertidas, informe.embudo.desembolsadas) == (1, 1)
    assert informe.corte == date(2026, 5, 1)


def test_intervalo_poisson():
    bajo, alto = intervalo_poisson(100, 100.0)
    assert bajo < 1 < alto and alto - bajo == pytest.approx(0.4, abs=0.02)
    assert intervalo_poisson(0, 2.0)[0] == 0


def test_un_rating_subestimado_es_rojo_y_alerta():
    otorgadas = [_otorgada(f"b{i}", "B", 0.04) for i in range(100)]
    registros = [_registro(f"b{i}", 12, {6: 90} if i < 15 else None) for i in range(100)]

    informe = calcular(otorgadas, registros)

    (b,) = informe.por_rating
    assert b.estado == "rojo" and b.ratio == pytest.approx(15 / 4, rel=0.01)
    assert any("Rating B" in a.texto and a.nivel == "rojo" for a in informe.alertas)


def test_con_pocos_creditos_no_opina():
    informe = calcular([_otorgada("a")], [_registro("a", 12, {6: 90})])

    assert informe.total.estado == "pocos-datos" and informe.alertas == []


def test_alerta_si_se_rompe_el_orden_de_los_ratings():
    otorgadas = [_otorgada(f"a{i}", "A", 0.02) for i in range(60)] + [_otorgada(f"c{i}", "C", 0.08) for i in range(60)]
    registros = [_registro(f"a{i}", 12, {6: 90} if i < 6 else None) for i in range(60)] + [
        _registro(f"c{i}", 12, {6: 90} if i < 2 else None) for i in range(60)
    ]

    alertas = [a.texto for a in calcular(otorgadas, registros).alertas]

    assert any("Se rompe el orden: el rating A defaultea más que el C" in t for t in alertas)


# --- contra la cartera sintética ---------------------------------------------


def _sintetica(desvios):
    """Evaluaciones repartidas entre ene-2025 y ago-2026, con mora generada desde su PD."""
    base = []
    for i, rating in enumerate(list(PD_POR_RATING) * 2400):
        mes = (i // 5) % 20
        evaluada = date(2025 + mes // 12, mes % 12 + 1, 10)
        base.append(sintetico_cartera.Otorgada(f"s{i}", evaluada, PD_POR_RATING[rating], rating, _oferta(12)))
    otorgadas = [
        Otorgada(
            o.solicitud_id, "pyme", datetime(o.evaluada_en.year, o.evaluada_en.month, 10), "pyme.v3", o.rating, o.pd
        )
        for o in base
    ]
    return calcular(otorgadas, sintetico_cartera.generar(base, date(2026, 11, 30), desvios=desvios))


def test_una_cartera_calibrada_no_es_roja():
    informe = _sintetica(())

    assert {g.clave: g.estado for g in informe.por_rating if g.estado == "rojo"} == {}
    assert 0.8 < informe.total.ratio < 1.25


def test_detecta_el_desvio_plantado_en_la_mora_temprana():
    informe = _sintetica([sintetico_cartera.desvio_plantado(date(2026, 11, 30))])

    assert any(a.texto.startswith("Rating C: sube la mora temprana") for a in informe.alertas)
    assert not any("sube la mora temprana" in a.texto and not a.texto.startswith("Rating C") for a in informe.alertas)


# --- repositorio ---------------------------------------------------------------


def test_el_repositorio_lee_las_otorgadas(tmp_path, reglas_pyme):
    repo = Repositorio(tmp_path / "relevo.sqlite")
    aprobada = repo.crear_solicitud(solicitud_pyme(), {"ventas_anuales": 240_000_000})
    evaluacion = evaluar(solicitud_pyme(), reglas_pyme, armar_consultor(BASE_PYME))
    assert evaluacion.veredicto is Veredicto.APROBADO
    repo.guardar_evaluacion(aprobada, evaluacion, datetime(2026, 1, 10, 9, 0))
    repo.crear_solicitud(solicitud_pyme())  # sin evaluar: no cuenta

    (otorgada,) = repo.otorgadas()

    assert (otorgada.solicitud_id, otorgada.segmento, otorgada.rating) == (aprobada, "pyme", evaluacion.rating)
    assert math.isclose(otorgada.pd, evaluacion.pd)
    assert otorgada.version_reglas == evaluacion.version_reglas


def test_una_pd_a_6_meses_se_compara_contra_el_default_en_6_meses():
    """El modelo de la Central es a 6 meses: un default en el mes 8 no cuenta, y la PD no se diluye."""
    otorgada = Otorgada("a", "pyme", datetime(2026, 1, 5), "pyme.v4", "C", 0.1, horizonte_meses=6)
    tarde = Otorgada("b", "pyme", datetime(2026, 1, 5), "pyme.v4", "C", 0.1, horizonte_meses=6)

    informe = calcular([otorgada, tarde], [_registro("a", 12), _registro("b", 12, {8: 90})])

    assert informe.total.meses_promedio == 6  # se observa hasta el horizonte del modelo
    assert informe.total.esperados == pytest.approx(0.2)  # la PD entera de cada crédito, no 6/12 de ella
    assert informe.total.observados == 0  # el default del mes 8 cae fuera del horizonte
    assert informe.total.pd_12m == pytest.approx(1 - 0.9**2)  # llevada a 12 meses para comparar modelos


# --- por modelo -----------------------------------------------------------------


def _de(modelo: str, id: str, pd: float = 0.04, horizonte: int = 12) -> Otorgada:
    return Otorgada(id, "pyme", datetime(2026, 1, 5), "pyme.v5", "B", pd, horizonte, modelo)


def test_por_modelo_junta_decisiones_calibracion_y_default_comparable():
    from relevo.repositorio import DecisionesModelo

    central = [_de("central@1", f"c{i}", pd=0.1, horizonte=6) for i in range(40)]
    control = [_de("pyme.v2.json", f"s{i}", pd=0.05) for i in range(10)]
    registros = [_registro(o.solicitud_id, 8, {7: 90} if i < 4 else None) for i, o in enumerate(central)]
    # el control a 12 meses: un default en el mes 4 cuenta en la ventana común; otro en el 9 no
    registros += [_registro("s0", 10, {4: 90}), _registro("s1", 10, {9: 90})]
    registros += [_registro(o.solicitud_id, 10) for o in control[2:]]
    decisiones = [DecisionesModelo("central@1", 90, 40, 5, 45), DecisionesModelo("pyme.v2.json", 20, 10, 0, 10)]

    informe = calcular(central + control, registros, decisiones=decisiones)

    c, s = informe.por_modelo
    assert (c.clave, s.clave) == ("central@1", "pyme.v2.json")
    assert c.tasa_aprobacion == pytest.approx(40 / 90) and c.tasa_derivacion == pytest.approx(5 / 90)
    assert c.meses_comparables == s.meses_comparables == 6  # el horizonte más corto
    # el default del mes 7 cae fuera de los 6 meses de la Central, tanto para el O/E como para la ventana
    assert (c.maduros, c.defaults, c.calibracion.observados) == (40, 0, 0)
    assert (s.maduros, s.defaults) == (10, 1)
    assert s.calibracion.observados == 2  # a su propio horizonte de 12 meses cuentan los dos
    assert s.ic_default[0] < 0.1 < s.ic_default[1]


def test_un_modelo_mal_calibrado_alerta_y_uno_solo_no_repite_el_total():
    malos = [_de("central@1", f"c{i}", pd=0.02, horizonte=6) for i in range(100)]
    buenos = [_de("pyme.v2.json", f"s{i}", pd=0.02) for i in range(100)]
    registros = [_registro(o.solicitud_id, 6, {5: 90} if i < 15 else None) for i, o in enumerate(malos)]
    registros += [_registro(o.solicitud_id, 6) for o in buenos]

    alertas = [a.texto for a in calcular(malos + buenos, registros).alertas]
    solo = calcular(malos, registros[:100])

    assert any(t.startswith("Modelo central@1:") and "subestima" in t for t in alertas)
    assert not any(t.startswith("Modelo pyme.v2.json") for t in alertas)
    assert not any(a.texto.startswith("Modelo ") for a in solo.alertas) and len(solo.por_modelo) == 1


def test_creditos_sin_modelo_registrado_van_aparte():
    informe = calcular([_otorgada("a"), _de("central@1", "b")], [_registro("a", 4), _registro("b", 4)])

    assert [m.clave for m in informe.por_modelo] == ["central@1", "sin registrar"]


def test_intervalo_wilson():
    from relevo.monitoreo import intervalo_wilson

    bajo, alto = intervalo_wilson(10, 100)
    assert bajo == pytest.approx(0.0552, abs=1e-3) and alto == pytest.approx(0.1744, abs=1e-3)
    assert intervalo_wilson(0, 20)[0] == 0


def _con_rating(modelo: str, id: str, rating: str, pd: float) -> Otorgada:
    return Otorgada(id, "pyme", datetime(2026, 1, 5), "pyme.v5", rating, pd, 12, modelo)


def test_cada_modelo_tiene_su_escala_de_ratings():
    """La A de un modelo no es la A de otro: no se suman, y el orden se mira dentro de cada escala."""
    central = [_con_rating("central@1", f"ca{i}", "A", 0.01) for i in range(60)]
    central += [_con_rating("central@1", f"cb{i}", "B", 0.05) for i in range(60)]
    control = [_con_rating("control.json", f"sa{i}", "A", 0.03) for i in range(60)]
    defaults = {"ca": 1, "cb": 6, "sa": 4}  # control A defaultea más que central B, pero son escalas distintas
    registros = [
        _registro(o.solicitud_id, 12, {6: 90} if int(o.solicitud_id[2:]) < defaults[o.solicitud_id[:2]] else None)
        for o in central + control
    ]

    informe = calcular(central + control, registros)

    assert [(g.modelo, g.clave, g.creditos) for g in informe.por_rating] == [
        ("central@1", "A", 60),
        ("central@1", "B", 60),
        ("control.json", "A", 60),
    ]
    assert set(informe.por_rating_cohorte) == {("central@1", "A"), ("central@1", "B"), ("control.json", "A")}
    assert not any("Se rompe el orden" in a.texto for a in informe.alertas)


def test_el_orden_roto_dentro_de_un_modelo_dice_de_cual():
    otorgadas = [_con_rating("central@1", f"a{i}", "A", 0.02) for i in range(60)]
    otorgadas += [_con_rating("central@1", f"c{i}", "C", 0.08) for i in range(60)]
    otorgadas += [_con_rating("control.json", f"s{i}", "A", 0.02) for i in range(60)]
    en_default = {f"a{i}" for i in range(6)} | {"c0", "c1"}  # la A de la Central defaultea más que su C
    registros = [_registro(o.solicitud_id, 12, {6: 90} if o.solicitud_id in en_default else None) for o in otorgadas]

    alertas = [a.texto for a in calcular(otorgadas, registros).alertas]

    assert any(t.startswith("Se rompe el orden de central@1: el rating A defaultea más que el C") for t in alertas)


def test_clave_rating():
    from relevo.monitoreo import clave_rating

    assert clave_rating("central@1", "A") == "central@1 · A" and clave_rating(None, "A") == "A"


def test_el_orden_no_se_mira_con_pocos_creditos():
    otorgadas = [_con_rating("m", f"a{i}", "A", 0.02) for i in range(10)]
    otorgadas += [_con_rating("m", f"c{i}", "C", 0.08) for i in range(60)]
    registros = [_registro(o.solicitud_id, 12, {6: 90} if o.solicitud_id in ("a0", "a1") else None) for o in otorgadas]

    assert not any("Se rompe el orden" in a.texto for a in calcular(otorgadas, registros).alertas)
