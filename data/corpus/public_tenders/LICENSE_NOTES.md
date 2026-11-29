# Licencia y reutilización: licitaciones PLACSP (CPV 72*)

## Fuentes consultadas (2026-11-28)

- Conjunto de datos: https://www.hacienda.gob.es/es-es/gobiernoabierto/datos%20abiertos/paginas/licitaciones_plataforma_contratacion.aspx
  Dice que es "información pública disponible para su reutilización". No nombra una licencia concreta.
- Ficha en datos.gob.es: el campo "Condiciones de uso" no indica Creative Commons; remite al Aviso legal de Hacienda. Tarifa: gratuita.
- Aviso legal de Hacienda: https://www.hacienda.gob.es/es-ES/Paginas/Avisolegal.aspx
  Sección "Condiciones generales para la reutilización de información", basada en la Ley 37/2007 y el Real Decreto 1495/2011.

## Frase clave

"Debe citarse la fuente de los documentos objeto de la reutilización."

## Condiciones (Aviso legal de Hacienda)

- Reutilización permitida, con fines comerciales y no comerciales, con licencia gratuita y no exclusiva.
- Atribución: citar la fuente. Redacción sugerida: "Origen de los datos: Ministerio de Hacienda."
- Mencionar la fecha de la última actualización, cuando figure en el documento original.
- No desnaturalizar el sentido de la información.
- No sugerir que el Ministerio participa, patrocina o respalda la reutilización.
- Conservar los metadatos sobre fecha de actualización y condiciones de reutilización.

## Conclusión

Los datos se pueden usar y versionar como una muestra pequeña, con atribución y sin alterar su sentido. El manifiesto
(`sample/_manifest.json`) lleva el origen y la fecha de descarga para cumplirlo.

Reservas, que mantienen la decisión del catálogo en `review` hasta que alguien las confirme:

- El texto verificado es el Aviso legal de Hacienda. No se localizó un aviso legal propio de la PLACSP
  (contrataciondelsectorpublico.gob.es) que lo contradiga o lo complete; no se ha leído.
- La licencia no es una estándar (CC-BY, etc.), así que la equivalencia con CC-BY es una interpretación, no un hecho.
- Los textos de los anuncios pueden contener datos personales (nombres en títulos o descripciones). El script borra contactos y
  adjudicatarios que parecen personas físicas, pero no depura el texto libre. Revisar antes de versionar.
- Los pliegos enlazados pueden tener derechos de terceros; solo se guardan URLs.

## Bloqueo en la descarga automática

El 2026-11-28 la descarga programática de
`https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3_202610.zip`
devolvió una página HTML "Request Rejected" (WAF del servidor) en lugar del ZIP, con `httpx` y un User-Agent identificado.
No se intentó esquivar el bloqueo. El script lo detecta (comprueba la firma ZIP) y aborta sin dejar ficheros.

La alternativa es la descarga manual, descrita en el apartado siguiente.

Nota: el host real de descarga es `contrataciondelsectorpublico.gob.es` (el que enlazan las páginas oficiales), no
`contrataciondelestado.es`; el script permite ambos.

## Regenerar la muestra

`raw/` (ZIP original) y `sample/` (muestra en JSON) están en `.gitignore`: un clon nuevo no las trae.

1. Abrir en el navegador el ZIP del mes (el nombre lleva `AAAAMM`; probado con octubre de 2026, 194 MB):
   `https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3_202610.zip`
2. Guardarlo en `data/corpus/public_tenders/raw/` (crear antes: `mkdir -p data/corpus/public_tenders/raw`).
3. Desde la raíz del repo (unos 30 s; borra los JSON que hubiera en `sample/`):

       uv run python scripts/fetch_placsp.py --zip data/corpus/public_tenders/raw/licitacionesPerfilesContratanteCompleto3_202610.zip --limit 200

4. Comprobar `sample/_manifest.json`. Con ese ZIP: 3.139 entradas CPV 72*, 1.951 licitaciones únicas, 200 escritas;
   importes 100 %, enlaces a pliegos 93,5 %, importe adjudicado 53 %.

El mismo ZIP da las mismas licitaciones; del manifiesto solo cambia `download_date`, que es la fecha de ejecución.

Límites de la muestra (revisada el 2026-11-29):

- Son las primeras 200 por orden de identificador, no una selección al azar.
- 52 tienen el primer CPV fuera de 72* y 37 una descripción de menos de 40 caracteres: combinar título y descripción.
- PII: 0 emails, DNI o teléfonos por regex y 3 adjudicatarios en blanco; los nombres de los pliegos no se han
  revisado a fondo. Regenerarla no la incluye en el RAG: la fuente sigue en `review`.
