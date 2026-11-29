# 0008 · Capas con contrato comprobado, sin reorganizar carpetas

**Estado:** aceptada (sesión 7, D-7.11).

## Contexto

El curso reorganiza su servicio en `foundation / domain / generation / ingestion / api` con un
contrato de importaciones escrito. Aquí había 4 ciclos entre paquetes y ninguna regla comprobada.
El contrato de la referencia tampoco se comprueba y su base lo incumple (4 imports y un ciclo).

## Decisión

- **Contrato como dato y como test** (`tests/test_layers.py`): cada paquete de `app/` declara de
  cuáles puede importar; un paquete o un import nuevo entre paquetes obliga a decidirlo. No hay
  lista de excepciones: al cortar los ciclos no hizo falta ninguna. También se comprueba que no hay ciclos.
- **Lo compartido baja a una capa neutra:** `app/errors.py`, `app/domain/` (tarifas y reglas de normalización)
  y `app/privacy/` (detección de PII). Los guardrails conservan la política.
- **Las piezas se encuentran solo en el conductor** (`services/llm_service.py`). RAG (`app/rag/`) no importará estado,
  revisión ni cliente del modelo: el embedding se le inyecta.
- **Un solo acceso a Langfuse** (`observability.langfuse_client`), que registra antes las máscaras de PII. `config` ya
  no configura trazas.
- **No se mueven carpetas en bloque.** Lo antiguo se mueve al tocarlo, en commits sin cambio de comportamiento.

## Alternativas descartadas

- **Migrar al árbol del curso:** 93 archivos de `app/` y los imports de otros 61, sin cambio de comportamiento, y los
  ciclos seguirían.
- **Una librería de contratos de imports:** otra dependencia para lo que resuelven 60 líneas con `ast`.

## Consecuencias

`llm_service.py` sigue siendo grande (1.300 líneas); partirlo es una tarea aparte. El test no ve imports dinámicos.

## Revisar cuando

Haya más de un conductor, o un cambio legítimo no quepa en la tabla.
