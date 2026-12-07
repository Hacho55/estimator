"""Ajuste de pgvector con pruebas registradas (sesión 8, fase 7; docs/plan-session-8-actualizacion.md). Sin servidor HTTP.

    uv run python scripts/tune_pgvector.py --real --queries holdout:30                            # gratis: vectores reales copiados
    uv run python scripts/tune_pgvector.py --synthetic 5000 --embedder fake --queries holdout:30  # gratis, solo prueba el banco
    uv run python scripts/tune_pgvector.py --real --synthetic 30000 --queries examples+synthetic:20 --repeat 3 \\
        --allow-spend --max-spend-usd 0.15                                                          # paga embeddings (se cachean)
    uv run python scripts/tune_pgvector.py --purge-real                                            # borra la copia real que quede

Escribe solo en una base aparte (``estimador_bench`` por defecto, en el mismo Postgres que ``DATABASE_URL``), que crea si
falta y migra con Alembic (y quita los índices vectoriales que dejan las migraciones); la base de la app solo se lee, en una
sesión de solo lectura. Mide la consulta en ``vector`` y, con ``halfvec``, la de la API (``ranking_statement``, desde la 0005)
frente a la verdad exacta (``enable_indexscan = off``) y deja ``experiments/pgvector/<UTC>/``
con ``results.json``, un CSV por experimento y ``report.md``. Embeber textos (chunks sintéticos, ``--queries examples`` o
``synthetic:M``) con el modelo real exige ``--allow-spend`` y ``--max-spend-usd``: antes de llamar se cuentan los tokens que
faltan en la caché (``experiments/pgvector/.cache/``) y se rechaza si la estimación (a precio estimado) pasa del tope.

La copia de los chunks reales se borra de la base de pruebas al terminar cada corrida (``real_copy_purged`` en
``results.json``): fuera de la base de la app, el olvido no la alcanzaría. Una corrida toma un bloqueo consultivo de la base de
pruebas: otra a la vez falla enseguida. Código de salida: 0 bien, 1 si falló algún experimento pedido (no las combinaciones
fallidas de E5, que se registran), 2 si los argumentos, la base o el tope lo impiden.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _portable(value: object) -> object:
    """Rutas relativas al repositorio en los resultados: el repositorio es público y no debe llevar rutas locales."""
    if not isinstance(value, Path):
        return value
    path = value.resolve()
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else path.name
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from app.persistence.models import VECTOR_DIMENSIONS  # noqa: E402
from scripts.pgvector_bench import database as db  # noqa: E402
from scripts.pgvector_bench import experiments as ex  # noqa: E402
from scripts.pgvector_bench.report import summary, write  # noqa: E402
from scripts.pgvector_bench.texts import (  # noqa: E402
    FAKE_WARNING,
    FakeEmbedder,
    PaidEmbedder,
    SpendRefused,
    generator_version,
    synthetic_queries,
    synthetic_texts,
)

OUTPUT = ROOT / "experiments" / "pgvector"
CACHE = OUTPUT / ".cache"
DEFAULT_BENCH = "estimador_bench"
KINDS = ("holdout", "examples", "synthetic")


class UsageError(ValueError):
    """Argumentos que no se pueden combinar: el mensaje sale por stderr y el código de salida es 2."""


@dataclass(frozen=True)
class QuerySpec:
    kind: str  # holdout | examples | synthetic
    count: int

    @property
    def text(self) -> str:
        return self.kind if self.kind == "examples" else f"{self.kind}:{self.count}"


def parse_queries(value: str) -> list[QuerySpec]:
    """``holdout:M``, ``synthetic:M``, ``examples`` o una suma de ellos (``examples+synthetic:20``), cada tipo una vez."""
    specs: list[QuerySpec] = []
    for part in (item.strip() for item in value.split("+")):
        if part == "examples":
            specs.append(QuerySpec("examples", 10))
            continue
        kind, _, count = part.partition(":")
        if kind not in ("holdout", "synthetic") or not count.isdigit() or int(count) < 1:
            raise UsageError(f"--queries no válido: {part!r} (holdout:M, synthetic:M, examples o una suma con +)")
        specs.append(QuerySpec(kind, int(count)))
    kinds = [spec.kind for spec in specs]
    if len(set(kinds)) != len(kinds):
        raise UsageError(f"--queries repite un tipo: {value!r}")
    return sorted(specs, key=lambda spec: KINDS.index(spec.kind))


def queries_text(specs: list[QuerySpec]) -> str:
    return "+".join(spec.text for spec in specs)


def _spec(specs: list[QuerySpec], kind: str) -> QuerySpec | None:
    return next((spec for spec in specs if spec.kind == kind), None)


def parse_experiments(value: str) -> list[str]:
    names = [name.strip().upper() for name in value.split(",") if name.strip()]
    unknown = [name for name in names if name not in ex.ALL]
    if unknown or not names:
        raise UsageError(f"experimentos desconocidos: {', '.join(unknown) or '(ninguno)'}; válidos: {', '.join(ex.ALL)}")
    return sorted(set(names), key=ex.ALL.index)


def parse_ef_values(value: str) -> list[int]:
    try:
        values = sorted({int(item) for item in value.split(",") if item.strip()})
    except ValueError:
        raise UsageError(f"--ef-search no válido: {value!r}") from None
    for item in values:
        db.set_ef_search(item)  # Valida el rango.
    if not values:
        raise UsageError("--ef-search vacío")
    return values


def real_fingerprint(chunks: list[dict[str, Any]]) -> dict[str, Any]:
    """La identidad del embedding de los vectores reales (``metadata['index']``): tiene que ser una sola."""
    fingerprints = {json.dumps(index, sort_keys=True): index for index in ((chunk.get("metadata") or {}).get("index") for chunk in chunks)}
    if len(fingerprints) != 1 or None in fingerprints.values():
        raise UsageError(f"los chunks reales no tienen una huella única de embedding ({len(fingerprints)} distintas)")
    return next(iter(fingerprints.values()))


def check_identity(fingerprint: dict[str, Any], embedder: PaidEmbedder) -> None:
    """Antes de pagar: los vectores nuevos tienen que salir del mismo modelo y dimensión que los reales, o no comparten geometría."""
    if fingerprint.get("model") != embedder.model or fingerprint.get("dimensions") != embedder.dimensions:
        raise UsageError(
            f"el embedder ({embedder.model}, {embedder.dimensions}) no es el de los vectores reales "
            f"({fingerprint.get('model')}, {fingerprint.get('dimensions')}): no se mezclan"
        )


def make_embedder(args: argparse.Namespace, texts_needed: bool) -> FakeEmbedder | PaidEmbedder | None:
    """El embedder de textos, solo si hace falta embeber alguno. Mezclar vectores reales con falsos no se admite."""
    if not texts_needed:
        return None
    if args.embedder == "fake":
        if args.real:
            raise UsageError("--embedder fake con --real mezclaría vectores reales y falsos: sus distancias no se comparan")
        return FakeEmbedder(VECTOR_DIMENSIONS)
    from app.config import get_settings

    settings = get_settings()
    if settings.EMBEDDING_DIMS != VECTOR_DIMENSIONS:
        raise UsageError(f"EMBEDDING_DIMS={settings.EMBEDDING_DIMS} no es la dimensión de la columna ({VECTOR_DIMENSIONS})")
    return PaidEmbedder(model=settings.EMBEDDING_MODEL, dimensions=VECTOR_DIMENSIONS, cache_dir=args.cache_dir,
                        allow_spend=args.allow_spend, max_spend_usd=args.max_spend_usd)


def labelled_queries(specs: list[QuerySpec], corpus_texts: list[str], seed: int) -> list[tuple[str, str, str]]:
    """Consultas con texto (se embeben), como (etiqueta, texto, familia): las de ``query_examples.py`` y las sintéticas, fuera del corpus."""
    labelled: list[tuple[str, str, str]] = []
    if _spec(specs, "examples"):
        from scripts.query_examples import QUERIES

        labelled += [(label, text, "examples") for label, text in QUERIES]
    if synthetic := _spec(specs, "synthetic"):
        texts = synthetic_queries(synthetic.count, seed, set(corpus_texts))
        labelled += [(f"sintética #{i + 1}", text, "synthetic") for i, text in enumerate(texts)]
    return labelled


def holdout_selection(args: argparse.Namespace, specs: list[QuerySpec], corpus: db.RealCorpus | None,
                      corpus_texts: list[str]) -> tuple[set[int], set[int]]:
    """Qué se aparta como consulta (``holdout:M``), con la semilla: ids de chunks reales o, sin ``--real``, posiciones sintéticas."""
    rng = random.Random(args.seed)
    holdout = _spec(specs, "holdout")
    if not holdout:
        return set(), set()
    if corpus is not None:
        if holdout.count >= len(corpus.chunks):
            raise UsageError(f"holdout:{holdout.count} deja el corpus vacío ({len(corpus.chunks)} chunks)")
        return {chunk["id"] for chunk in rng.sample(corpus.chunks, holdout.count)}, set()
    if holdout.count >= len(corpus_texts):
        raise UsageError(f"holdout:{holdout.count} deja el corpus vacío ({len(corpus_texts)} chunks)")
    return set(), set(rng.sample(range(len(corpus_texts)), holdout.count))


def load(args: argparse.Namespace, engine: Any, specs: list[QuerySpec], embedder: FakeEmbedder | PaidEmbedder | None,
         corpus: db.RealCorpus | None, corpus_texts: list[str], held: set[int], held_positions: set[int], *,
         insert_synthetic: bool = True) -> tuple[list[ex.Query], dict]:
    """Carga el corpus en la base de pruebas y devuelve las consultas (sus vectores, calculados aquí y fuera de los tiempos).

    La copia real se inserta siempre (cada corrida la borra al terminar). Con ``insert_synthetic=False`` (``--reuse-corpus`` y
    el manifiesto coincide) la parte sintética no se escribe: solo se rehacen las consultas.
    """
    queries: list[ex.Query] = []
    real_loaded = held_out = 0
    if corpus is not None:
        queries += [ex.Query(f"chunk {chunk['id']}", np.asarray(chunk["embedding"], dtype=np.float32), "holdout")
                    for chunk in corpus.chunks if chunk["id"] in held]
        kept = [chunk for chunk in corpus.chunks if chunk["id"] not in held]
        db.insert_real(engine, corpus, kept)
        real_loaded, held_out = len(kept), len(held)
    synthetic_loaded = 0
    if corpus_texts:
        document_id = db.insert_synthetic_document(engine, args.seed, len(corpus_texts)) if insert_synthetic else None
        for start in range(0, len(corpus_texts), db.INSERT_BATCH):
            part = corpus_texts[start : start + db.INSERT_BATCH]
            if not insert_synthetic:  # El corpus ya está: solo hacen falta los vectores de las consultas apartadas.
                held_here = [p for p in range(start, start + len(part)) if p in held_positions]
                vectors = embedder.embed([corpus_texts[p] for p in held_here]) if held_here else []
                queries += [ex.Query(f"sintético #{p}", vector, "holdout") for p, vector in zip(held_here, vectors, strict=True)]
                synthetic_loaded += len(part) - len(held_here)
                continue
            vectors = embedder.embed(part)
            rows = []
            for offset, (text, vector) in enumerate(zip(part, vectors, strict=True)):
                position = start + offset
                if position in held_positions:
                    queries.append(ex.Query(f"sintético #{position}", vector, "holdout"))
                else:
                    rows.append((position, text, vector))
            db.insert_synthetic_chunks(engine, document_id, rows)
            synthetic_loaded += len(rows)
            if (start // db.INSERT_BATCH) % 10 == 9 or start + len(part) == len(corpus_texts):
                print(f"  sintéticos: {start + len(part)}/{len(corpus_texts)}", flush=True)
        held_out += len(held_positions)
    labelled = labelled_queries(specs, corpus_texts, args.seed)
    if labelled:
        vectors = embedder.embed([text for _, text, _ in labelled])
        queries += [ex.Query(label, vector, family) for (label, _, family), vector in zip(labelled, vectors, strict=True)]
    return queries, {"real": real_loaded, "synthetic": synthetic_loaded, "held_out": held_out}


def expected_signature(args: argparse.Namespace, specs: list[QuerySpec], corpus: db.RealCorpus | None,
                       corpus_texts: list[str]) -> dict[str, Any]:
    """Lo que tendría que haber en la base de pruebas tras cargar este corpus (para ``--reuse-corpus``)."""
    holdout = _spec(specs, "holdout")
    held = holdout.count if holdout else 0
    real = len(corpus.chunks) - held if corpus is not None else 0
    synthetic = len(corpus_texts) - (held if corpus is None else 0)
    return {"real": real, "synthetic": synthetic,
            "synthetic_document": {"seed": args.seed, "count": len(corpus_texts)} if corpus_texts else None}


def embedder_identity(embedder: FakeEmbedder | PaidEmbedder | None) -> dict[str, Any] | None:
    if embedder is None:
        return None
    if isinstance(embedder, PaidEmbedder):
        return {"kind": "openai", "model": embedder.model, "dimensions": embedder.dimensions}
    return {"kind": "fake", "dimensions": embedder.dimensions}


def expected_manifest(args: argparse.Namespace, embedder: FakeEmbedder | PaidEmbedder | None, corpus: db.RealCorpus | None,
                      corpus_texts: list[str], held: set[int], held_positions: set[int]) -> dict[str, Any]:
    """Lo que describe una carga completa (``bench_manifest``): ``--reuse-corpus`` solo reutiliza si todo coincide."""
    return {
        "version": 1,
        "synthetic": ({"count": len(corpus_texts), "seed": args.seed, "generator": generator_version(),
                       "embedder": embedder_identity(embedder)} if corpus_texts else None),
        "real": ({"chunks": len(corpus.chunks), "documents": len(corpus.documents), "fingerprint": db.real_copy_fingerprint(corpus)}
                 if corpus is not None else None),
        "holdout": {"real_ids": sorted(held), "synthetic_positions": sorted(held_positions)},
    }


def can_reuse(stored: dict[str, Any] | None, expected: dict[str, Any], signature: dict[str, Any], expected_sig: dict[str, Any]) -> bool:
    """Reutilizar exige el manifiesto idéntico y que la parte sintética de la base sea la que dice (la real se recarga siempre)."""
    synthetic = {key: value for key, value in signature.items() if key != "real"}
    return stored == expected and synthetic == {key: value for key, value in expected_sig.items() if key != "real"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Mide configuraciones de pgvector en una base aparte y registra los resultados.")
    parser.add_argument("--real", action="store_true", help="copia los chunks reales (con sus vectores) de la base de la app; gratis")
    parser.add_argument("--synthetic", type=int, default=0, metavar="N", help="añade N chunks sintéticos de nuestro dominio")
    parser.add_argument("--embedder", choices=("openai", "fake"), default="openai",
                        help="cómo se embeben los textos: el modelo del proyecto (exige --allow-spend si falta algo en la caché) o "
                             "un hash del texto (gratis; sus resultados no sirven para decidir)")
    parser.add_argument("--allow-spend", action="store_true", help="permite llamar a la API de embeddings (cuesta dinero; exige --max-spend-usd)")
    parser.add_argument("--max-spend-usd", type=float,
                        help="tope de gasto en USD de esta corrida (finito y positivo; solo lo que falta en la caché, a precio estimado)")
    parser.add_argument("--queries", default="holdout:30", help="holdout:M (chunks apartados, gratis), synthetic:M, examples o una suma con +")
    parser.add_argument("--experiments", default=",".join(ex.ALL), help="lista separada por comas (E1..E7)")
    parser.add_argument("--ef-search", default=",".join(map(str, ex.DEFAULT_EF_VALUES)), help="valores del barrido de E3")
    parser.add_argument("--index-type", choices=("vector", "halfvec"), default="vector", help="índice que barre E3 (halfvec: con el cast)")
    parser.add_argument("--m", type=int, default=16, help="m del índice de E3")
    parser.add_argument("--ef-construction", type=int, default=128, help="ef_construction del índice de E3")
    parser.add_argument("--reuse-corpus", action="store_true",
                        help="si el manifiesto de la última carga completa coincide (embedder, generador y semilla, tamaños, huella de la "
                             "copia real y consultas apartadas), no recarga la parte sintética; la copia real (--real) se recarga siempre, "
                             "porque cada corrida la borra al terminar")
    parser.add_argument("--repeat", type=int, default=1, help="construcciones de cada índice (E1–E4, E6); E5 y E7 construyen una vez")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--warmup", type=int, default=1, help="ejecuciones de calentamiento por consulta")
    parser.add_argument("--runs", type=int, default=5, help="ejecuciones medidas por consulta")
    parser.add_argument("--no-force-index", action="store_true", help="mide con índice sin enable_seqscan=off (el planificador decide)")
    parser.add_argument("--server-profile", default="sin etiqueta",
                        help="etiqueta del perfil del servidor (E6). defaults y directo se comprueban contra SHOW y se rechazan si no "
                             "coinciden; otra etiqueta se admite y queda como no validada")
    parser.add_argument("--bench-db", default=DEFAULT_BENCH, help="base de pruebas (*_bench o *_bench_test)")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    parser.add_argument("--cache-dir", type=Path, default=CACHE)
    parser.add_argument("--purge-real", action="store_true",
                        help="mantenimiento: borra de la base de pruebas la copia de los chunks reales (y VACUUM) y termina")
    return parser


def prepare(args: argparse.Namespace) -> dict[str, Any]:
    """Todo lo que se decide antes de escribir en ninguna base: argumentos, corpus real, identidad del embedding y presupuesto."""
    specs = parse_queries(args.queries)
    selected = parse_experiments(args.experiments)
    ef_values = parse_ef_values(args.ef_search)
    if not args.real and args.synthetic <= 0:
        raise UsageError("hace falta un corpus: --real, --synthetic N o los dos")
    if args.synthetic < 0 or args.warmup < 0 or args.runs < 1 or args.repeat < 1:
        raise UsageError("--synthetic y --warmup no pueden ser negativos; --runs y --repeat tienen que ser al menos 1")
    if args.allow_spend and args.max_spend_usd is None:
        raise UsageError("--allow-spend exige --max-spend-usd con un tope positivo")
    if args.max_spend_usd is not None and (not math.isfinite(args.max_spend_usd) or args.max_spend_usd <= 0):
        raise UsageError(f"--max-spend-usd tiene que ser un número finito y positivo: {args.max_spend_usd!r}")
    db.bench_url(args.bench_db)  # Nombre válido, de hasta 63 bytes y distinto de la base de la app; aún sin conectar.
    e3_index = db.IndexSpec("bench_e3_hnsw", kind=args.index_type, m=args.m, ef_construction=args.ef_construction)
    e3_index.create_sql()  # Valida m y ef_construction.
    corpus_texts = synthetic_texts(args.synthetic, args.seed) if args.synthetic else []
    needed = corpus_texts + [text for _, text, _ in labelled_queries(specs, corpus_texts, args.seed)]
    embedder = make_embedder(args, bool(needed))
    corpus = fingerprint = estimate = None
    if isinstance(embedder, PaidEmbedder):  # Solo lee la caché: sin permiso o por encima del tope, se para aquí.
        estimate = embedder.check_budget(needed)
        print(f"Embeddings: {estimate['texts']} textos · {estimate['missing_texts']} fuera de la caché · {estimate['missing_tokens']} tokens "
              f"≈ {estimate['estimated_cost_usd']:.4f} USD a un precio ESTIMADO de {estimate['estimated_price_usd_per_mtok']} USD/M "
              f"(tope {estimate['max_spend_usd']})", flush=True)
    if args.real:
        source = db.source_engine(db.source_url())
        try:
            corpus = db.read_real(source)
        finally:
            source.dispose()
        if not corpus.chunks:
            raise UsageError("la base de la app no tiene chunks con vector: ingiere el histórico antes (scripts/query_examples.py)")
        fingerprint = real_fingerprint(corpus.chunks)
        if isinstance(embedder, PaidEmbedder):
            check_identity(fingerprint, embedder)  # Antes de cualquier llamada: las hace load().
    held, held_positions = holdout_selection(args, specs, corpus, corpus_texts)
    return {"specs": specs, "selected": selected, "ef_values": ef_values, "embedder": embedder, "corpus": corpus,
            "corpus_texts": corpus_texts, "fingerprint": fingerprint, "estimate": estimate, "e3_index": e3_index,
            "held": held, "held_positions": held_positions}


def purge_only(args: argparse.Namespace) -> int:
    """``--purge-real``: quita de la base de pruebas la copia real que haya quedado (y ``VACUUM``). Sin migrar ni cargar."""
    try:
        url = db.bench_url(args.bench_db)
    except db.NotBenchDatabase as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if not db.database_exists(url):
        print(f"La base {url.database} no existe: nada que borrar.")
        return 0
    engine = db.bench_engine(url)
    try:
        db.verify_database(engine, url.database)
        if not db.has_vector_tables(engine):
            print(f"La base {url.database} no tiene tablas vectoriales: nada que borrar.")
            return 0
        with db.run_lock(engine):
            before = db.real_rows(engine)
            purged = db.purge_real(engine)
            after = db.real_rows(engine)
    except (db.BenchBusy, db.NotBenchDatabase) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    print(f"Copia real en {url.database}: antes {before['documents']} documentos / {before['chunks']} chunks · borrados "
          f"{purged['documents']} / {purged['chunks']} · después {after['documents']} / {after['chunks']} (VACUUM ANALYZE hecho).")
    return 0 if after == {"documents": 0, "chunks": 0} else 1


def failures(experiments: dict[str, Any]) -> tuple[list[str], int]:
    """Experimentos que fallaron enteros y combinaciones de E5 que fallaron (fallo parcial conocido: no cambia el código de salida)."""
    failed = [name for name, result in experiments.items() if result.get("error")]
    e5 = experiments.get("E5")
    partial = sum(1 for row in e5["rows"] if row.get("error")) if e5 and not e5.get("error") else 0
    return failed, partial


def main(argv: list[str] | None = None) -> int:
    """0 si todo fue bien (E5 puede traer combinaciones fallidas: se registran y se avisa); 1 si falló algún experimento pedido;
    2 si los argumentos, la base o el tope de gasto lo impiden (o la base de pruebas está ocupada por otra corrida)."""
    args = build_parser().parse_args(argv)
    if args.purge_real:
        return purge_only(args)
    try:
        plan = prepare(args)
    except (UsageError, db.NotBenchDatabase, SpendRefused, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    embedder, specs = plan["embedder"], plan["specs"]
    if isinstance(embedder, FakeEmbedder):
        print(f"\n{FAKE_WARNING}\n", file=sys.stderr)

    url = db.bench_url(args.bench_db)
    created = db.ensure_database(url)
    engine = db.bench_engine(url)
    purge: dict[str, int] | None = None
    copy_started = False
    try:
        db.verify_database(engine, url.database)  # La base abierta es exactamente la pedida, antes de Alembic o de escribir.
        with db.run_lock(engine):
            profile_validated = db.check_server_profile(args.server_profile, db.server_settings(engine))
            print(f"Base de pruebas {url.database}: {'creada' if created else 'ya existía'}; migraciones…", flush=True)
            db.migrate(url)
            try:
                expected = expected_manifest(args, embedder, plan["corpus"], plan["corpus_texts"], plan["held"], plan["held_positions"])
                reuse = args.reuse_corpus and can_reuse(
                    db.read_manifest(engine), expected, db.signature(engine),
                    expected_signature(args, specs, plan["corpus"], plan["corpus_texts"]),
                )
                if reuse:
                    print("El corpus sintético ya está en la base de pruebas (manifiesto igual): no se recarga.", flush=True)
                    with engine.begin() as conn:
                        db.drop_vector_indexes(conn)
                    if plan["corpus"] is not None:
                        db.purge_real(engine)  # Por si una corrida anterior murió sin borrarla.
                else:
                    db.reset(engine)
                    print("Cargando el corpus…", flush=True)
                copy_started = plan["corpus"] is not None
                queries, loaded = load(args, engine, specs, embedder, plan["corpus"], plan["corpus_texts"], plan["held"],
                                       plan["held_positions"], insert_synthetic=not reuse)
                if not reuse:
                    db.write_manifest(engine, expected)  # Solo tras una carga completa.
                db.analyze(engine)
                bench = ex.Bench(engine=engine, queries=queries, warmup=args.warmup, runs=args.runs, repeat=args.repeat,
                                 ef_values=plan["ef_values"], force_index=not args.no_force_index, server_profile=args.server_profile,
                                 e3_index=plan["e3_index"])
                environment = db.environment(engine)
                corpus = db.composition(engine) | loaded
                print(f"Corpus: {corpus['chunks']} chunks · {len(queries)} consultas · verdad de fondo…", flush=True)
                truth = ex.ground_truth(bench)
                results: dict[str, Any] = {
                    "run_id": datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"),
                    "embedder": embedder.label if embedder else "none",
                    "warning": FAKE_WARNING if isinstance(embedder, FakeEmbedder) else None,
                    "environment": environment,
                    "server_profile": {"label": args.server_profile, "validated": profile_validated},
                    "corpus": corpus,
                    "real_fingerprint": plan["fingerprint"],
                    "queries": {"spec": queries_text(specs), "count": len(queries), "labels": [query.label for query in queries]},
                    "seed": args.seed,
                    "args": {key: _portable(value) for key, value in vars(args).items()},
                    "measurement": {"warmup": args.warmup, "runs": args.runs, "k": ex.K, "force_index": bench.force_index,
                                    "ef_search_values": plan["ef_values"], "repeat": args.repeat, "single_build": list(ex.SINGLE_BUILD),
                                    "e3_index": {"kind": args.index_type, "m": args.m, "ef_construction": args.ef_construction},
                                    "corpus_reused": reuse},
                    "ground_truth": truth,
                }
                results["experiments"] = ex.run(bench, plan["selected"], environment)
                if isinstance(embedder, PaidEmbedder):
                    results["embedding_spend"] = {"estimate": plan["estimate"], "actual": embedder.usage()}
            finally:
                if copy_started:  # La copia real no se queda en la base de pruebas, pase lo que pase.
                    purge = db.purge_real(engine)
                    print(f"Copia real borrada de {url.database}: {purge['documents']} documentos, {purge['chunks']} chunks.", flush=True)
    except (UsageError, SpendRefused, db.BenchBusy, db.ProfileMismatch, db.NotBenchDatabase) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    results["real_copy_purged"] = purge is not None if plan["corpus"] is not None else None
    results["real_copy_purge"] = purge
    failed, partial = failures(results["experiments"])
    results["failed_experiments"], results["e5_failed_combinations"] = failed, partial
    folder = args.output_dir / results["run_id"]
    write(results, folder)
    print()
    print(summary(results))
    if results["warning"]:
        print(f"{FAKE_WARNING}\n", file=sys.stderr)
    if partial:
        print(f"Aviso: E5 tiene {partial} combinaciones fallidas (registradas en results.json); no cambia el código de salida.", file=sys.stderr)
    if failed:
        print(f"Error: fallaron {', '.join(failed)} (registrado en results.json).", file=sys.stderr)
    print(f"Resultados en {folder}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
