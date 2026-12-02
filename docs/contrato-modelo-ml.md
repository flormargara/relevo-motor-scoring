# Contrato del modelo de ML

Cómo Relevo consulta un modelo de ML que vive en otro repositorio (ADR 0010). Cualquier servicio que cumpla este contrato se puede conectar: Relevo no sabe cómo está hecho el modelo.

Relevo lo encuentra en `RELEVO_MODELO_URL`. Si existe `RELEVO_MODELO_TOKEN`, lo manda como `Authorization: Bearer <token>`. El servidor de prueba (`python -m relevo.modelo_prueba`) cumple este contrato con una PD falsa.

## `POST /v1/pd`: la PD de un solicitante

```json
{"cuit": "30712345671", "segmento": "pyme", "periodo": 202605, "modelo": "pyme-gbm", "version": "2026.11.1"}
```

- `segmento`: `pyme` o `monotributista`.
- `periodo` (AAAAMM): **opcional.** Si no se manda, el modelo usa el último período disponible. Si se manda, **el modelo no puede usar datos posteriores a este período**. Relevo lo manda en simulaciones y backtests, para que una evaluación histórica no vea el futuro; en evaluaciones en vivo puede omitirlo. En los dos casos la respuesta dice qué período usó (`periodo_datos`), y Relevo lo guarda en el snapshot.
- `modelo` y `version`: los del descriptor en `modelos/`. Un servicio puede servir varios modelos y versiones a la vez, que es lo que permite tener modelos en sombra y splits.

### Respuestas

**200**: el modelo tiene datos del CUIT.

```json
{
  "pd": 0.034,
  "rating": "C",
  "modelo": "pyme-gbm",
  "version": "2026.11.1",
  "periodo_datos": 202604
}
```

- **`pd`** es la probabilidad de default al horizonte que declara el modelo (`horizonte_meses` en `GET /v1/modelos`), entre 0 y 1. Default es 90 días de mora o más dentro de ese horizonte. El descriptor de `modelos/` declara el mismo `horizonte_meses` (12 si no lo dice, como el scorecard), y Relevo lo guarda con cada evaluación: el monitoreo mide el default dentro de ese horizonte y el simulador lleva la PD a 12 meses para comparar modelos.
- **`rating`** es el rating que asigna el modelo, siempre presente. Puede tener cualquier escala (5, 9 u otra); el modelo declara la suya en `GET /v1/modelos`. Relevo no lo recalcula con la PD: la política decide cómo usarlo. Si llega un rating que no está en la escala del descriptor, Relevo lo trata como sin PD y aplica `si_no_disponible`.
- **`periodo_datos`** es el último período que usó el modelo. No puede ser posterior a `periodo`, si se mandó.
- **`modelo` y `version`** dicen qué modelo y versión respondieron.

El contrato no devuelve factores explicativos. Si el informe del caso los necesita, van en un endpoint aparte, a definir.

**404**: el modelo no tiene datos del CUIT hasta ese período. Relevo lo toma como **sin antecedentes**, que es un dato y no una falla (ADR 0003).

**400 o 422**: el pedido no es válido; por ejemplo, un modelo o una versión que el servicio no tiene. Relevo lo toma como **no disponible** y no reintenta.

**5xx, timeout o error de red**: Relevo lo toma como **no disponible**. Reintenta según `config/fuentes.yaml`. Si después sigue sin respuesta, aplica la regla `si_no_disponible` (ADR 0006).

## `GET /v1/modelos`: los modelos que sirve

```json
{
  "modelos": [
    {
      "modelo": "pyme-gbm",
      "version": "2026.11.1",
      "segmento": "pyme",
      "ratings": ["A", "B", "C", "D", "E"],
      "horizonte_meses": 12,
      "entrenado_en": "2026-11-10",
      "periodos_entrenamiento": [202401, 202512],
      "exclusion_reservados": {"regla": "md5-8hex-mod100", "porcentaje": 5},
      "metricas": {"auc": 0.78, "ks": 0.42}
    }
  ]
}
```

**`horizonte_meses`** es el horizonte de la PD: los meses en los que se mide el default. Relevo usa el del descriptor y lo compara con este; si el servicio no lo publica, no avisa.

**`exclusion_reservados`** es obligatorio: declara que el entrenamiento excluyó los CUIT reservados para la demo (ADR 0009), con la misma regla y el mismo porcentaje que `relevo.reservados`.

Backoffice muestra un aviso en cinco casos:

- La versión que usan las reglas no está publicada en el servicio.
- La versión no declara la exclusión.
- La versión declara otra regla u otro porcentaje.
- La versión publica una escala de `ratings` distinta de la del descriptor.
- La versión publica un `horizonte_meses` distinto del del descriptor.

Para excluirlos en SQL (duckdb), usá `relevo.reservados.sql_reservado()`:

```sql
WHERE NOT (('0x' || left(md5(CAST(cuit AS VARCHAR)), 8))::UBIGINT % 100 < 5)
```

## El descriptor en `modelos/`

```json
{
  "tipo": "externo",
  "modelo": "pyme-gbm",
  "version": "2026.11.1",
  "ratings": ["A", "B", "C", "D", "E"]
}
```

`ratings` es la escala del modelo: solo los nombres, en orden. La política la necesita para fijar la decisión y el spread de cada rating. Los cortes no están en el descriptor: el rating lo asigna el modelo y llega en la respuesta.

Relevo hace un `POST /v1/pd` por cada modelo que nombran las reglas: el que decide, los del split y los de sombra. Si un modelo falla y otro responde, la falla queda anotada solo para ese modelo.

Las reglas lo usan como a cualquier scorecard: `scorecard: {modelo: pyme-gbm.2026-11.json, si_no_disponible: derivar}`. Si el modelo no responde o no tiene datos del CUIT, no hay PD y la evaluación se deriva o se rechaza, según `si_no_disponible`.

Con split y sombra:

```yaml
scorecard:
  split:
    - {modelo: pyme-gbm.2026-11.json, peso: 50}
    - {modelo: pyme-gbm.2026-12.json, peso: 50}
  semilla: experimento-diciembre   # opcional; por defecto sale de los modelos del split
  sombra: [pyme.v2.json]           # se calculan y se guardan, no deciden
  si_no_disponible: derivar
```

Cada modelo devuelve su propio rating, y los del split pueden tener escalas distintas: la política tiene que fijar la decisión y el spread de los ratings de todos.
