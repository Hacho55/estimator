"""Generador determinista del corpus sintético de la sesión 6 (plan §7.2 y §7.3).

Produce, bajo ``--out`` (por defecto ``data/corpus``):

* ``historical_budgets/*.json``: presupuestos en bruto, con defectos sembrados.
* ``meeting_transcripts/*.txt``: transcripciones generadas **a partir** de 1–3 presupuestos.
* ``proposals_docx``, ``signed_contracts_pdf``, ``rate_cards``: formatos regenerables (no versionados).
* ``manifest.json``: semilla, recuentos y cada defecto con ``{defect, file, field, expected_destination}``.
* ``retrieval_golden.yaml``: transcripción → presupuestos relevantes, y consultas fuera de cobertura.
* ``seeded_people.yaml``: personas sembradas para el test de olvido.

Sin red ni LLM. La misma semilla da los mismos bytes en JSON, TXT, YAML y manifiesto.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import random
import re
import statistics
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from app.domain.rates import RATE_CARD  # noqa: E402
from evals.pdf import text_pdf  # noqa: E402

DEFAULT_SEED = 6
DEFAULT_OUT = ROOT / "data" / "corpus"

# --------------------------------------------------------------------------- calibración
# Referencia: PROMISE (Desharnais, Maxwell y China). No se descarga: solo se imita su forma.
# El esfuerzo en horas es de cola larga (lognormal): mediana de unos cientos de horas y un
# p90 de unas 1.800 h, con extremos de 40 h a 4.000 h. Con sigma = 1,0 el p90 es
# mediana * exp(1,2816) = 3,6 * mediana. Se usa 540 como parámetro: el cap de 4.000 h, el redondeo a 4 h
# y el factor por tipo de proyecto bajan la mediana medida a unas 450–500 h (p90 de unas 1.750 h).
HOURS_MEDIAN = 540.0
HOURS_SIGMA = 1.0
HOURS_MIN, HOURS_MAX = 40.0, 4000.0
# Desviación real frente a lo estimado: sesgo a la baja (las estimaciones se quedan cortas).
OVERRUN_MEAN, OVERRUN_SD = 0.12, 0.15
OVERRUN_MIN, OVERRUN_MAX = -0.10, 0.45
TEAM_RANGE = (1, 8)
WEEKS_RANGE = (2, 40)
HOURS_QUANTUM = 4  # Horas por tarea múltiplos de 4: permite expresarlas en días (8 h) sin pérdida.

# --------------------------------------------------------------------------- vocabulario
SECTORS: dict[str, dict] = {
    "logistica": {
        "label": "logística",
        "objs": ["inventario multi-almacén", "seguimiento de envíos", "planificación de rutas"],
        "constraints": ["integración con el WMS actual", "trazabilidad por lote"],
        "descriptors": ["Operador logístico con {n} almacenes", "Distribuidor con {n} centros de reparto"],
        "companies": ["Logística Norte", "TransIberia Cargo", "Almacenes del Ebro"],
        "public": "Autoridad Portuaria de Valdemar",
        "techs": ["SAP EWM", "Spring Boot"],
    },
    "salud": {
        "label": "salud",
        "objs": ["gestión de citas", "historia clínica", "telemedicina"],
        "constraints": ["cumplimiento del RGPD en datos de salud", "integración con el sistema HIS"],
        "descriptors": ["Cadena de clínicas con {n} centros", "Laboratorio con {n} sedes"],
        "companies": ["Clínicas Mediterráneo", "Laboratorios Vallés", "Centro Médico Aurora"],
        "public": "Servicio de Salud del Alto Tajo",
        "techs": ["HL7 FHIR", "Keycloak"],
    },
    "educacion": {
        "label": "educación",
        "objs": ["campus virtual", "matrícula online", "evaluación continua"],
        "constraints": ["inicio de sesión único con el centro", "accesibilidad WCAG"],
        "descriptors": ["Red de colegios con {n} centros", "Academia de formación con {n} aulas"],
        "companies": ["Colegios Valdeluz", "Campus Atlántico", "Formación Cierzo"],
        "public": "Consorcio Universitario de Levante",
        "techs": ["Moodle", "Keycloak"],
    },
    "banca": {
        "label": "banca",
        "objs": ["onboarding digital", "scoring de riesgo", "gestión de tarjetas"],
        "constraints": ["auditoría completa de accesos", "firma electrónica cualificada"],
        "descriptors": ["Entidad financiera regional con {n} oficinas", "Cooperativa de crédito con {n} sucursales"],
        "companies": ["Caja Rural del Duero", "Finanzas Meridiano", "Banco Cantábrico Digital"],
        "public": "Instituto de Crédito Territorial",
        "techs": ["Kafka", "Redsys"],
    },
    "seguros": {
        "label": "seguros",
        "objs": ["tramitación de siniestros", "emisión de pólizas", "portal de mediadores"],
        "constraints": ["integración con el core de pólizas", "trazabilidad regulatoria"],
        "descriptors": ["Aseguradora con {n} mediadores", "Correduría con {n} oficinas"],
        "companies": ["Seguros Albatros", "Correduría Mirador", "Mutua Tramontana"],
        "public": "Consorcio de Garantías Aseguradoras",
        "techs": ["Guidewire", "Camunda"],
    },
    "retail": {
        "label": "retail y e-commerce",
        "objs": ["fidelización de clientes", "catálogo omnicanal", "click and collect"],
        "constraints": ["pagos con Redsys", "sincronización de stock con tienda"],
        "descriptors": ["Cadena de tiendas con {n} locales", "Tienda online con {n} referencias activas"],
        "companies": ["Moda Calle Mayor", "Hogar Bellavista", "Deportes Cumbre"],
        "public": "Mercados Municipales de Valdecastro",
        "techs": ["Shopify", "Redsys"],
    },
    "industria": {
        "label": "industria",
        "objs": ["mantenimiento predictivo", "control de producción", "trazabilidad de piezas"],
        "constraints": ["conexión con PLC en planta", "integración con el MES"],
        "descriptors": ["Fábrica de componentes con {n} líneas", "Fabricante con {n} plantas"],
        "companies": ["Metalúrgica Garona", "Plásticos del Segura", "Talleres Sierra Nevada"],
        "public": "Centro Tecnológico Industrial del Sur",
        "techs": ["OPC UA", "InfluxDB"],
    },
    "energia": {
        "label": "energía",
        "objs": ["lectura de contadores", "autoconsumo solar", "gestión de incidencias de red"],
        "constraints": ["datos horarios de consumo", "integración con SCADA"],
        "descriptors": ["Comercializadora con {n} mil clientes", "Instaladora fotovoltaica con {n} equipos"],
        "companies": ["Energías del Guadiana", "Solar Levante", "Eólica Pirineos"],
        "public": "Agencia Regional de la Energía de Castilla",
        "techs": ["InfluxDB", "MQTT"],
    },
    "administracion_publica": {
        "label": "administración pública",
        "objs": ["sede electrónica", "cita previa", "registro de expedientes"],
        "constraints": ["identificación con Cl@ve", "cumplimiento del ENS"],
        "descriptors": ["Ayuntamiento con {n} mil habitantes", "Diputación con {n} servicios"],
        "companies": ["Gestión Local Integral", "Consultora Municipal Ibérica", "Servicios Públicos Digitales"],
        "public": "Ayuntamiento de Valdecastro",
        "techs": ["Cl@ve", "FACe", "Facturae"],
    },
    "turismo": {
        "label": "turismo",
        "objs": ["reservas de hotel", "check-in online", "gestión de excursiones"],
        "constraints": ["integración con el channel manager", "multidioma"],
        "descriptors": ["Grupo hotelero con {n} hoteles", "Touroperador con {n} destinos"],
        "companies": ["Hoteles Costa Brava Plus", "Rutas del Camino", "Viajes Isla Bonita"],
        "public": "Patronato Provincial de Turismo",
        "techs": ["Redsys", "Booking API"],
    },
    "legal": {
        "label": "legal",
        "objs": ["gestión de expedientes", "firma de documentos", "agenda de plazos"],
        "constraints": ["secreto profesional y control de accesos", "firma electrónica con certificado"],
        "descriptors": ["Despacho de abogados con {n} letrados", "Asesoría jurídica con {n} profesionales"],
        "companies": ["Bufete Alcántara", "Asesores Legales Mediterráneo", "Notaría Digital Ibérica"],
        "public": "Colegio de Abogados de Valdemar",
        "techs": ["LexNET", "DocuSign"],
    },
    "agro": {
        "label": "agroalimentario",
        "objs": ["trazabilidad de cosechas", "gestión de cooperativa", "riego inteligente"],
        "constraints": ["trabajo sin cobertura en campo", "cuaderno de explotación oficial"],
        "descriptors": ["Cooperativa agrícola con {n} socios", "Productor de aceite con {n} fincas"],
        "companies": ["Cooperativa Vega Baja", "Aceites del Alto Aragón", "Frutas Huerta Real"],
        "public": "Consejería de Agricultura de la Mancha Alta",
        "techs": ["LoRaWAN", "QGIS"],
    },
    "medios": {
        "label": "medios de comunicación",
        "objs": ["gestor de contenidos", "archivo audiovisual", "suscripciones digitales"],
        "constraints": ["publicación en varios canales", "picos de tráfico en eventos"],
        "descriptors": ["Grupo editorial con {n} cabeceras", "Productora audiovisual con {n} estudios"],
        "companies": ["Prensa Ibérica del Norte", "Radio Horizonte", "Estudios Luna Nueva"],
        "public": "Corporación Autonómica de Radio y Televisión",
        "techs": ["Elasticsearch", "Stripe"],
    },
    "ong": {
        "label": "tercer sector",
        "objs": ["gestión de donantes", "voluntariado", "memoria de impacto"],
        "constraints": ["presupuesto muy ajustado", "cumplimiento del RGPD con datos de donantes"],
        "descriptors": ["Fundación con {n} empleados", "Asociación con {n} voluntarios activos"],
        "companies": ["Fundación Horizonte Solidario", "Asociación Manos Unidas del Sur", "Cruz del Camino ONG"],
        "public": "Instituto de la Juventud de Extremadura",
        "techs": ["CiviCRM", "Redsys"],
    },
}
UNCOVERED_SECTORS = {
    "aeroespacial": {"label": "aeroespacial", "company": "Aeroestructuras del Tajo",
                     "objs": ["mantenimiento de aeronaves", "trazabilidad de piezas de satélite"]},
    "defensa": {"label": "defensa", "company": "Sistemas Tácticos Ibéricos", "objs": ["inventario de material", "gestión documental restringida"]},
}
TYPES = ["web", "movil", "integracion_erp_crm", "datos_bi", "ia_ml", "migracion_cloud", "mantenimiento_evolutivo", "mvp"]
TYPE_SIZE = {"web": 1.0, "movil": 1.1, "integracion_erp_crm": 1.0, "datos_bi": 1.1, "ia_ml": 1.4, "migracion_cloud": 1.3,
             "mantenimiento_evolutivo": 0.5, "mvp": 0.6}
TYPE_TITLE = {
    "web": "Portal web de {obj}", "movil": "App móvil de {obj}", "integracion_erp_crm": "Integración de {obj} con ERP y CRM",
    "datos_bi": "Cuadro de mando de {obj}", "ia_ml": "Modelo predictivo para {obj}", "migracion_cloud": "Migración a la nube de {obj}",
    "mantenimiento_evolutivo": "Mantenimiento evolutivo de {obj}", "mvp": "MVP de {obj}",
}
TYPE_NEED = {
    "web": "una plataforma web para {obj}", "movil": "una aplicación móvil para {obj}", "integracion_erp_crm": "integrar {obj} con nuestro ERP y CRM",
    "datos_bi": "un cuadro de mando para analizar {obj}", "ia_ml": "un modelo predictivo aplicado a {obj}",
    "migracion_cloud": "migrar a la nube nuestro sistema de {obj}", "mantenimiento_evolutivo": "mantener y evolucionar el sistema actual de {obj}",
    "mvp": "un producto mínimo viable para validar {obj}",
}
TYPE_TECHS = {
    "web": ["React", "Angular", "Vue.js", "Node.js", "Spring Boot", "Django", "PostgreSQL"],
    "movil": ["Flutter", "React Native", "Kotlin", "Swift", "Firebase"],
    "integracion_erp_crm": ["SAP", "Odoo", "Salesforce", "Dynamics 365", "MuleSoft", "RabbitMQ", "API REST"],
    "datos_bi": ["Power BI", "Tableau", "Apache Airflow", "dbt", "Snowflake", "Python"],
    "ia_ml": ["Python", "scikit-learn", "PyTorch", "FastAPI", "MLflow"],
    "migracion_cloud": ["AWS", "Azure", "Kubernetes", "Terraform", "Docker"],
    "mantenimiento_evolutivo": ["Java", "PHP", "Laravel", ".NET", "Jenkins"],
    "mvp": ["Next.js", "Supabase", "Stripe", "Vercel", "TypeScript"],
}
# (fase, tarea, rol canónico, peso)
TASKS: dict[str, list[tuple[str, str, str, float]]] = {
    "web": [
        ("Descubrimiento", "Análisis y arquitectura", "backend", 0.08), ("Diseño", "Diseño de interfaz y prototipos", "ux_ui", 0.12),
        ("Frontend", "Maquetación e interfaz de usuario", "frontend", 0.20), ("Backend", "API y lógica de negocio", "backend", 0.22),
        ("Backend", "Gestión de usuarios y permisos", "fullstack", 0.08), ("Calidad", "Pruebas funcionales y de aceptación", "qa", 0.10),
        ("Despliegue", "Entornos y despliegue continuo", "devops", 0.07), ("Gestión", "Gestión del proyecto", "pm", 0.08),
    ],
    "movil": [
        ("Diseño", "Flujos y prototipo de la app", "ux_ui", 0.12), ("Frontend", "App cliente iOS y Android", "frontend", 0.30),
        ("Backend", "API móvil", "backend", 0.20), ("Backend", "Notificaciones push", "backend", 0.07),
        ("Calidad", "Pruebas en dispositivos", "qa", 0.12), ("Despliegue", "Publicación en tiendas", "devops", 0.06),
        ("Gestión", "Gestión del proyecto", "pm", 0.08), ("Frontend", "Integración con servicios nativos", "fullstack", 0.05),
    ],
    "integracion_erp_crm": [
        ("Análisis", "Análisis de interfaces y mapeo", "backend", 0.12), ("Backend", "Conector con el ERP", "backend", 0.26),
        ("Backend", "Transformación y mapeo de datos", "backend", 0.16), ("Frontend", "Panel de incidencias", "frontend", 0.10),
        ("Calidad", "Pruebas de contrato", "qa", 0.12), ("Despliegue", "Monitorización y alertas", "devops", 0.08),
        ("Gestión", "Gestión del proyecto", "pm", 0.08), ("Backend", "Sincronización con el CRM", "fullstack", 0.08),
    ],
    "datos_bi": [
        ("Datos", "Modelado del almacén de datos", "backend", 0.16), ("Datos", "Pipelines de carga (ETL)", "backend", 0.24),
        ("Visualización", "Cuadros de mando", "frontend", 0.18), ("Diseño", "Diseño de visualizaciones", "ux_ui", 0.08),
        ("Calidad", "Validación de datos", "qa", 0.10), ("Infraestructura", "Infraestructura de datos", "devops", 0.10),
        ("Gestión", "Gestión del proyecto", "pm", 0.08), ("Datos", "Carga histórica", "backend", 0.06),
    ],
    "ia_ml": [
        ("Datos", "Preparación y limpieza de datos", "backend", 0.22), ("Modelo", "Entrenamiento y evaluación del modelo", "backend", 0.26),
        ("Servicio", "Servicio de inferencia (API)", "fullstack", 0.14), ("Frontend", "Interfaz de consulta", "frontend", 0.10),
        ("Calidad", "Validación de resultados", "qa", 0.10), ("Despliegue", "MLOps y despliegue", "devops", 0.10),
        ("Gestión", "Gestión del proyecto", "pm", 0.08),
    ],
    "migracion_cloud": [
        ("Planificación", "Inventario y plan de migración", "devops", 0.12), ("Infraestructura", "Zona de aterrizaje y red", "devops", 0.18),
        ("Migración", "Migración de aplicaciones", "backend", 0.24), ("Migración", "Migración de datos", "backend", 0.16),
        ("Calidad", "Pruebas de rendimiento", "qa", 0.10), ("Despliegue", "Corte y puesta en producción", "devops", 0.12),
        ("Gestión", "Gestión del proyecto", "pm", 0.08),
    ],
    "mantenimiento_evolutivo": [
        ("Mantenimiento", "Corrección de errores", "fullstack", 0.22), ("Evolutivo", "Evolutivos funcionales", "fullstack", 0.30),
        ("Evolutivo", "Refactorización", "backend", 0.14), ("Despliegue", "Actualización de dependencias", "devops", 0.08),
        ("Calidad", "Pruebas de regresión", "qa", 0.14), ("Gestión", "Gestión de incidencias", "pm", 0.12),
    ],
    "mvp": [
        ("Definición", "Definición del alcance mínimo", "pm", 0.10), ("Diseño", "Prototipo de interfaz", "ux_ui", 0.14),
        ("Desarrollo", "Desarrollo del núcleo", "fullstack", 0.40), ("Desarrollo", "Autenticación y cuentas", "fullstack", 0.10),
        ("Calidad", "Pruebas básicas", "qa", 0.10), ("Despliegue", "Despliegue inicial", "devops", 0.08),
    ],
}
# Alias sucios con los que aparece cada rol canónico en el CRM.
ROLE_ALIASES = {
    "frontend": ["front", "Front-End", "Frontend", "desarrollador front"],
    "backend": ["back", "Back-End", "backend dev", "Backend"],
    "fullstack": ["full stack", "Full-Stack", "fullstack dev"],
    "ux_ui": ["UX", "UI/UX", "diseñador UX", "diseño"],
    "qa": ["QA", "tester", "testing"],
    "devops": ["DevOps", "sysadmin cloud", "infra"],
    "pm": ["PM", "jefe de proyecto", "project manager"],
}
RISKS = [
    "Los requisitos pueden crecer durante el desarrollo.", "Retrasos en la entrega de accesos y credenciales por parte del cliente.",
    "La calidad de los datos de origen es inferior a la esperada.", "Dependencia de un tercero para la integración.",
    "Disponibilidad limitada del equipo del cliente para validaciones.", "Cambios normativos durante el proyecto.",
    "Complejidad de la migración de datos heredados.", "Picos de carga no previstos en producción.",
]
ASSUMPTIONS = [
    "Un solo idioma (español).", "El cliente aporta los datos iniciales en CSV.", "Entornos de preproducción proporcionados por el cliente.",
    "Las validaciones del cliente se resuelven en un máximo de 3 días laborables.", "No incluye hosting ni licencias de terceros.",
    "Una única divisa (EUR).",
]
PAYMENT_TERMS = ["30 días", "60 días", "50% al inicio y 50% a la entrega", "Mensual por hitos"]
FIRST_NAMES = ["Carmen", "Pablo", "Sofía", "Daniel", "Irene", "Álvaro", "Natalia", "Sergio", "Beatriz", "Rubén", "Paula", "Héctor", "Inés",
               "Gonzalo", "Alicia", "Tomás", "Raquel", "Iván", "Nuria", "Adrián", "Silvia", "Óscar", "Patricia", "Cristian", "Mónica",
               "Fernando", "Teresa", "Julián", "Rocío", "Emilio"]
SURNAMES = ["García", "Martín", "López", "Sánchez", "Romero", "Navarro", "Torres", "Domínguez", "Gil", "Vázquez", "Serrano", "Blanco",
            "Molina", "Castro", "Ortega", "Rubio", "Delgado", "Marín", "Iglesias", "Medina", "Cortés", "Garrido", "Santos", "Castillo",
            "Lozano", "Guerrero", "Cano", "Prieto", "Méndez", "Cruz"]
AGENCY_SALES = ["Javier Moreno", "Lucía Prieto Calvo"]
AGENCY_TECH = ["Andrés Villalba", "Marta Cordero Núñez"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Personas sembradas (derecho al olvido): cada una es el contacto de un cliente con varios proyectos.
SEEDED = [
    {"key": "laura", "name": "Laura Fernández", "email": "laura@lognorte.test", "phone": "+34 612 345 678", "dni": None,
     "sector": "logistica", "kind": "company", "client": "Logística Norte"},
    {"key": "marcos", "name": "Marcos Ibáñez Ruiz", "email": "marcos.ibanez@correo.test", "phone": "+34 655 019 283", "dni": "12345678Z",
     "sector": "agro", "kind": "freelancer", "client": None},
    {"key": "elena", "name": "Elena Sanz Prieto", "email": "elena.sanz@valdecastro.test", "phone": "+34 91 555 01 42", "dni": None,
     "sector": "administracion_publica", "kind": "public", "client": "Ayuntamiento de Valdecastro"},
]

# Cantidades de cada defecto: (corpus completo, --small)
PLAN = {
    "currency_lower": (6, 1), "currency_symbol": (6, 1), "date_dmy": (6, 1), "date_text": (6, 1), "amount_string": (4, 1),
    "placeholder_client_name": (2, 1), "placeholder_client_profile": (2, 1), "materialized_risks_empty": (2, 1),
    "materialized_risks_na": (2, 1), "materialized_risks_null": (2, 1), "negative_amount": (1, 1), "version_same_authority": (2, 1),
    "version_different_authority": (3, 1), "role_outside_rate_card": (3, 1), "days_unit": (8, 1), "hours_comma": (4, 1),
    "pii_person_name": (8, 1), "pii_email": (6, 1), "pii_phone": (6, 1), "pii_dni": (4, 1), "pii_client_code": (4, 1),
    "client_profile_inference": (1, 1), "cancelled_zero_margin": (1, 1),
}


# --------------------------------------------------------------------------- utilidades
def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", ".", strip_accents(text).lower()).strip(".")


def dni_for(number: int) -> str:
    return f"{number:08d}{'TRWAGMYFPDXBNJZSQVHLCKE'[number % 23]}"


def fmt_hours(value: float) -> int | float:
    return int(value) if float(value).is_integer() else value


def quantize(hours: float) -> int:
    return max(HOURS_QUANTUM, HOURS_QUANTUM * round(hours / HOURS_QUANTUM))


def spanish_phone(rng: random.Random) -> str:
    digits = f"{rng.randint(0, 99999999):08d}"
    if rng.random() < 0.5:
        return f"+34 6{digits[0:2]} {digits[2:5]} {digits[5:8]}"
    return f"6{digits[0:2]} {digits[2:4]} {digits[4:6]} {digits[6:8]}"


# --------------------------------------------------------------------------- modelo
@dataclass
class Client:
    key: str
    name: str
    kind: str  # company | freelancer | public
    code: str
    contact_name: str
    contact_email: str
    contact_phone: str
    variants: list[str]
    profile: str
    sector: str
    dni: str | None = None


@dataclass
class Version:
    number: int
    authority: str
    signed_at: date
    tasks: list[dict]  # name, phase, role, hours
    total_amount: int
    estimated_hours: float | None = None
    materialized: list[str] | None = None
    overrun: float | None = None

    @property
    def total_hours(self) -> float:
        return float(sum(t["hours"] for t in self.tasks))


@dataclass
class Project:
    idx: int
    year: int
    sector: str
    ptype: str
    obj: str
    title: str
    client: Client
    variant: str
    summary: str
    technologies: list[str]
    team: list[dict]
    weeks: tuple[int, int]
    assumptions: list[str]
    risks: list[str]
    status: str
    margin: float
    payment: str
    notes: str
    profile: str = ""
    versions: list[Version] = field(default_factory=list)
    transcript_ids: list[str] = field(default_factory=list)
    first_date: date = date(2024, 1, 1)
    budget_id: str = ""


@dataclass
class BudgetFile:
    name: str
    project: Project
    version: Version
    raw: dict
    is_latest: bool = True


@dataclass
class Transcript:
    tid: str
    sector: str
    when: date
    text: str
    relevant: list[str]
    legacy: bool
    project: Project | None


@dataclass
class Corpus:
    seed: int
    small: bool
    projects: list[Project]
    files: list[BudgetFile]
    transcripts: list[Transcript]
    defects: list[dict]
    uncovered: list[str]
    clients: list[Client]
    extra_files: dict[str, dict] = field(default_factory=dict)


# --------------------------------------------------------------------------- clientes
def build_clients(rng: random.Random) -> list[Client]:
    used_names = {s["name"] for s in SEEDED}

    def person() -> str:
        while True:
            name = f"{rng.choice(FIRST_NAMES)} {rng.choice(SURNAMES)}"
            if name not in used_names:
                used_names.add(name)
                return name

    clients: list[Client] = []
    code = 1000
    for sector, data in SECTORS.items():
        seeded = {s["kind"]: s for s in SEEDED if s["sector"] == sector}
        row: list[Client] = []
        for base in data["companies"]:
            s = seeded.get("company") if seeded.get("company") and seeded["company"]["client"] == base else None
            contact = s["name"] if s else person()
            domain = re.sub(r"[^a-z]", "", slug(base))[:10] + ".test"
            email = s["email"] if s else f"{slug(contact)}@{domain}"
            phone = s["phone"] if s else spanish_phone(rng)
            variants = [f"{base} SL", strip_accents(base).upper(), f"{base}, S.L."]
            n = rng.randint(3, 60)
            profile = rng.choice(data["descriptors"]).format(n=n)
            code += 1
            row.append(Client(f"{sector}:{base}", base, "company", f"CLI-{code:04d}", contact, email, phone, variants, profile, sector))
        # autónomo (persona física, PII)
        s = seeded.get("freelancer")
        name = s["name"] if s else person()
        phone = s["phone"] if s else spanish_phone(rng)
        email = s["email"] if s else f"{slug(name)}@correo.test"
        dni = s["dni"] if s else dni_for(rng.randint(10_000_000, 79_999_999))
        code += 1
        profile = f"Profesional autónomo del sector {data['label']} con {rng.randint(3, 25)} clientes recurrentes"
        row.append(Client(f"{sector}:freelancer", name, "freelancer", f"CLI-{code:04d}", name, email, phone,
                          [name, strip_accents(name).upper()], profile, sector, dni))
        # administración
        s = seeded.get("public")
        pub = data["public"]
        contact = s["name"] if s else person()
        code += 1
        profile = f"Organismo público del sector {data['label']} con {rng.randint(40, 900)} empleados"
        row.append(Client(f"{sector}:public", pub, "public", f"CLI-{code:04d}", contact, s["email"] if s else f"{slug(contact)}@gob.test",
                          s["phone"] if s else spanish_phone(rng), [pub, strip_accents(pub).upper()], profile, sector))
        # el cliente con persona sembrada va primero (se asigna al primer proyecto del sector)
        lead = next((i for i, c in enumerate(row) if c.contact_name in {s["name"] for s in SEEDED}), 0)
        clients.extend(row[lead:] + row[:lead])
    return clients


# --------------------------------------------------------------------------- proyectos
HOURS_CHAINS_COMPLETED = [(["signed"], 0.72), (["proposal", "signed"], 0.08), (["signed", "actual"], 0.12),
                          (["proposal", "signed", "actual"], 0.04), (["draft", "proposal", "signed"], 0.03),
                          (["draft", "proposal", "signed", "actual"], 0.01)]
FORCED_CHAINS = {0: ["signed"], 1: ["proposal", "signed", "actual"], 2: ["signed", "actual"], 3: ["signed", "actual"],
                 4: ["signed", "actual"], 5: ["signed", "actual"]}


def weighted(rng: random.Random, options: list[tuple[list[str], float]]) -> list[str]:
    roll, acc = rng.random(), 0.0
    for chain, weight in options:
        acc += weight
        if roll < acc:
            return chain
    return options[-1][0]


def make_tasks(rng: random.Random, ptype: str, hours: float) -> list[dict]:
    template = TASKS[ptype]
    count = min(len(template), max(4, round(hours / 24)))
    keep = sorted(rng.sample(range(len(template)), count))
    rows = [template[i] for i in keep]
    weights = [w * rng.uniform(0.7, 1.3) for _, _, _, w in rows]
    total = sum(weights)
    return [{"name": name, "phase": phase, "role": role, "hours": quantize(hours * w / total)}
            for (phase, name, role, _), w in zip(rows, weights, strict=True)]


def amount_for(rng: random.Random, tasks: list[dict]) -> int:
    base = sum(t["hours"] * RATE_CARD[t["role"]]["rate_eur_hour"] for t in tasks)
    return int(round(base * rng.uniform(0.97, 1.06) / 10) * 10)


def build_team(rng: random.Random, tasks: list[dict], hours: float) -> tuple[list[dict], tuple[int, int]]:
    size = max(TEAM_RANGE[0], min(TEAM_RANGE[1], round(rng.uniform(0.6, 1.4) * (1 + math.sqrt(hours / 4000) * 7))))
    weekly = rng.uniform(10, 28)  # horas por persona y semana
    weeks = max(WEEKS_RANGE[0], min(WEEKS_RANGE[1], round(hours / (size * weekly))))
    by_role: dict[str, float] = {}
    for t in tasks:
        by_role[t["role"]] = by_role.get(t["role"], 0) + t["hours"]
    ordered = sorted(by_role, key=lambda r: (-by_role[r], r))
    roles = ordered[:size]
    team = [{"role": role, "count": 1 + (size - len(roles) if i == 0 else 0),
             "dedication": 1 if i == 0 else rng.choice([0.3, 0.4, 0.5, 0.6, 0.8, 1.0])} for i, role in enumerate(roles)]
    return team, (weeks, min(WEEKS_RANGE[1], weeks + max(1, round(weeks * 0.2))))


def make_projects(rng: random.Random, small: bool, clients: list[Client]) -> list[Project]:
    total = 15 if small else 150
    sector_keys = list(SECTORS)
    cancelled_n, progress_n = (1, 1) if small else (8, 6)
    pool = list(range(10, total)) if not small else [total - 1, total - 2]
    special = rng.sample(pool, cancelled_n + progress_n)
    cancelled, in_progress = set(special[:cancelled_n]), set(special[cancelled_n:])
    by_sector: dict[str, list[Client]] = {s: [c for c in clients if c.sector == s] for s in sector_keys}
    used_in_sector: dict[str, int] = {s: 0 for s in sector_keys}
    projects: list[Project] = []
    for i in range(total):
        sector = sector_keys[i % 14] if (small or i < 70) else rng.choice(sector_keys)
        data = SECTORS[sector]
        year = 2024 if i == 0 else (2022 if (small and i == 1) else (2025 if (small and i == 2) else rng.choice([2021, 2022, 2023, 2024, 2025])))
        ptype = "web" if i == 0 else (TYPES[i % 8] if i < 16 else rng.choice(TYPES))
        obj = "inventario multi-almacén" if i == 0 else rng.choice(data["objs"])
        ordered = by_sector[sector]
        k = used_in_sector[sector]
        used_in_sector[sector] += 1
        client = ordered[k % len(ordered)] if (k < len(ordered) or rng.random() < 0.7) else rng.choice(ordered)
        variant = client.variants[0] if i == 0 else rng.choice(client.variants)
        hours = HOURS_MEDIAN * rng.lognormvariate(0, HOURS_SIGMA) * TYPE_SIZE[ptype]
        hours = max(HOURS_MIN + 8, min(HOURS_MAX - 20, hours))  # margen para el redondeo a 4 h por tarea
        if i == 0:
            tasks = [{"name": n, "phase": ph, "role": r, "hours": h} for n, ph, r, h in [
                ("Diseño UI", "Diseño", "ux_ui", 48), ("API de inventario", "Backend", "backend", 72), ("Roles y acceso", "Backend", "backend", 24),
                ("Panel de métricas", "Frontend", "frontend", 36), ("Pruebas", "Calidad", "qa", 32)]]
        else:
            tasks = make_tasks(rng, ptype, hours)
        signed_hours = float(sum(t["hours"] for t in tasks))
        team, weeks = build_team(rng, tasks, signed_hours)
        if i == 0:
            # Copia del primer ejemplo del prompt (inv-2024): la ingesta debe mandarlo a cuarentena.
            summary = (
                "El cliente necesita una plataforma web para gestionar stock por almacén, "
                "con roles de operario y supervisor, alertas de rotura y un panel de métricas. "
                "El diseño de pantallas todavía no existe."
            )
            profile = "SaaS B2B de logística, unos 200 almacenes"
            title = "Plataforma web de inventario"
            techs = ["React", "Node.js", "PostgreSQL"]
        else:
            profile = client.profile
            title = TYPE_TITLE[ptype].format(obj=obj)
            summary = f"Desarrollo de {TYPE_NEED[ptype].format(obj=obj)}. Condicionante principal: {rng.choice(data['constraints'])}."
            techs = rng.sample(TYPE_TECHS[ptype], min(len(TYPE_TECHS[ptype]), rng.randint(2, 3))) + [rng.choice(data["techs"])]
        techs = list(dict.fromkeys(techs))
        status = "cancelled" if i in cancelled else ("in_progress" if i in in_progress else "completed")
        if i in FORCED_CHAINS:
            chain = FORCED_CHAINS[i]
        elif status == "cancelled":
            chain = rng.choice([["proposal"], ["draft", "proposal"], ["proposal", "signed"]])
        elif status == "in_progress":
            chain = rng.choice([["signed"], ["proposal", "signed"]])
        else:
            chain = weighted(rng, HOURS_CHAINS_COMPLETED)
        project = Project(
            idx=i, year=year, sector=sector, ptype=ptype, obj=obj, title=title, client=client, variant=variant, summary=summary,
            technologies=techs, team=team, weeks=weeks, assumptions=rng.sample(ASSUMPTIONS, rng.randint(2, 3)),
            risks=rng.sample(RISKS, rng.randint(2, 4)), status=status, margin=round(rng.uniform(0.08, 0.30), 2),
            payment=rng.choice(PAYMENT_TERMS), notes=rng.choice(["Cliente exigente con los plazos.", "Posible ampliación en la siguiente fase.",
                                                                 "Renovación del acuerdo marco prevista.", "Sin observaciones."]),
            profile=profile,
        )
        project.first_date = date(year, rng.randint(3, 11), rng.randint(1, 28))
        project.budget_id = f"BUDGET-{year}-{i + 1:04d}"
        project.versions = build_versions(rng, project, tasks, chain, i)
        projects.append(project)
    return projects


def build_versions(rng: random.Random, project: Project, signed_tasks: list[dict], chain: list[str], idx: int) -> list[Version]:
    versions: list[Version] = []
    when = project.first_date
    estimated = float(sum(t["hours"] for t in signed_tasks))
    for number, authority in enumerate(chain, start=1):
        if authority == "signed":
            tasks = copy.deepcopy(signed_tasks)
        elif authority == "actual":
            tasks = copy.deepcopy(signed_tasks)
        else:
            factor = rng.uniform(0.75, 1.25) if authority == "draft" else rng.uniform(0.9, 1.1)
            tasks = [{**t, "hours": quantize(t["hours"] * factor * rng.uniform(0.9, 1.1))} for t in signed_tasks]
            if authority == "draft" and len(tasks) > 4 and rng.random() < 0.3:
                tasks.pop(rng.randrange(len(tasks)))
        overrun = materialized = est = None
        if authority == "actual":
            overrun = 0.0 if idx == 2 else max(OVERRUN_MIN, min(OVERRUN_MAX, rng.gauss(OVERRUN_MEAN, OVERRUN_SD)))
            noise = [rng.uniform(0.85, 1.15) for _ in tasks]
            scale = estimated * (1 + overrun) / sum(t["hours"] * n for t, n in zip(tasks, noise, strict=True))
            for t, n in zip(tasks, noise, strict=True):
                t["hours"] = quantize(t["hours"] * n * scale)
            overrun = sum(t["hours"] for t in tasks) / estimated - 1
            est = estimated
            if idx == 2:
                materialized = []
            elif overrun >= 0.25:
                materialized = rng.sample(project.risks, min(len(project.risks), rng.randint(2, 3)))
            elif overrun >= 0.08 or (overrun >= 0.0 and rng.random() < 0.3):
                materialized = rng.sample(project.risks, 1)
            else:
                materialized = []
        versions.append(Version(number, authority, when, tasks, amount_for(rng, tasks), est, materialized, overrun))
        when = when + timedelta(days=rng.randint(7, 30) if authority != "signed" else rng.randint(60, 200))
    return versions


# --------------------------------------------------------------------------- presupuestos en bruto
def alias_role(rng: random.Random, role: str, prob: float = 0.3) -> str:
    return rng.choice(ROLE_ALIASES[role]) if rng.random() < prob else role


def render_budget(rng: random.Random, project: Project, version: Version) -> dict:
    phases: dict[str, list[dict]] = {}
    for t in version.tasks:
        phases.setdefault(t["phase"], []).append(
            {"name": t["name"], "role": alias_role(rng, t["role"]), "quantity": fmt_hours(t["hours"]), "unit": "hours"})
    client = project.client
    raw: dict = {
        "budget_id": project.budget_id,
        "version": version.number,
        "authority": version.authority,
        "status": project.status,
        "client": {"name": project.variant, "code": client.code, "kind": client.kind, "contact_name": client.contact_name,
                   "contact_email": client.contact_email},
        "client_profile": project.profile,
        "sector": project.sector,
        "project_type": project.ptype,
        "title": project.title,
        "summary": project.summary,
        "currency": "EUR",
        "signed_at": version.signed_at.isoformat(),
        "technologies": list(project.technologies),
        "phases": [{"name": name, "tasks": tasks} for name, tasks in phases.items()],
        "team": [{**m, "role": alias_role(rng, m["role"], 0.15)} for m in project.team],
        "duration_weeks": {"min": project.weeks[0], "max": project.weeks[1]},
        "total_amount": version.total_amount,
    }
    if version.authority == "actual":
        raw["estimated_hours"] = fmt_hours(version.estimated_hours or 0)
    raw.update({"assumptions": list(project.assumptions), "risks": list(project.risks)})
    if version.authority == "actual":
        raw["materialized_risks"] = list(version.materialized or [])
    raw.update({"margin_pct": project.margin, "payment_terms": project.payment, "internal_notes": project.notes, "related_transcript_ids": []})
    return raw


def file_name(project: Project, version: Version) -> str:
    return f"{project.budget_id}.json" if version.number == 1 else f"{project.budget_id}-v{version.number}.json"


# --------------------------------------------------------------------------- defectos
class Planter:
    def __init__(self, rng: random.Random, files: list[BudgetFile], projects: list[Project], small: bool) -> None:
        self.rng, self.files, self.projects, self.small = rng, files, projects, small
        self.used: set[str] = set()
        self.fatal: set[str] = set()
        self.fields: set[tuple[str, str]] = set()
        self.defects: list[dict] = []

    def n(self, name: str) -> int:
        return PLAN[name][1 if self.small else 0]

    def pick(self, pred, *, fatal: bool = False, latest: bool = True, key: str = "") -> BudgetFile | None:
        """Elige un fichero. Los defectos fatales van solos; los blandos evitan los fatales y el mismo campo dos veces."""
        base = [f for f in self.files if f.project.idx != 0 and pred(f) and (f.is_latest or not latest) and (f.name, key) not in self.fields]
        tiers = [[f for f in base if f.name not in self.used]]
        if not fatal:
            tiers.append([f for f in base if f.name not in self.fatal])
        for tier in tiers:
            if tier:
                chosen = self.rng.choice(tier)
                self.fields.add((chosen.name, key))
                self.used.add(chosen.name)
                if fatal:
                    self.fatal.add(chosen.name)
                return chosen
        return None

    def log(self, defect: str, f: BudgetFile, field_path: str, dest: str, value, detail: str = "") -> None:
        self.defects.append({"defect": defect, "file": f"historical_budgets/{f.name}", "field": field_path, "expected_destination": dest,
                             "value": value, "detail": detail})

    # ---- fatales (cuarentena o descarte): cada uno en un fichero propio
    def plant_fatal(self) -> None:
        rng = self.rng
        self.defects.append({"defect": "duplicate_of_example_inv_2024", "file": f"historical_budgets/{self.files[0].name}", "field": "title",
                             "expected_destination": "quarantine", "value": "inv-2024",
                             "detail": "mismo proyecto que el ejemplo inv-2024 del CAG con otro id y otras horas: possible_duplicate"})
        self.fatal.add(self.files[0].name)
        self.used.add(self.files[0].name)
        for _ in range(self.n("placeholder_client_name")):
            f = self.pick(lambda x: x.project.status == "completed" and x.project.client.kind == "company" and x.version.authority != "actual",
                          fatal=True)
            if f:
                f.raw["client"]["name"] = "TBD"
                self.log("placeholder_client_name", f, "client.name", "quarantine", "TBD", "nulo disfrazado: sin cliente no hay client_key")
        for _ in range(self.n("role_outside_rate_card")):
            f = self.pick(lambda x: x.project.status == "completed" and x.version.authority != "actual", fatal=True)
            if f:
                p = rng.randrange(len(f.raw["phases"]))
                t = rng.randrange(len(f.raw["phases"][p]["tasks"]))
                f.raw["phases"][p]["tasks"][t]["role"] = "data scientist"
                self.log("role_outside_rate_card", f, f"phases[{p}].tasks[{t}].role", "quarantine", "data scientist",
                         "rol fuera de RATE_CARD")
        for _ in range(self.n("negative_amount")):
            f = self.pick(lambda x: x.project.status == "completed" and x.version.authority != "actual", fatal=True)
            if f:
                f.raw["total_amount"] = -abs(int(f.raw["total_amount"]) // 20 or 500)
                self.log("negative_amount", f, "total_amount", "discard", f.raw["total_amount"], "nota de crédito")
        for _ in range(self.n("cancelled_zero_margin")):
            f = self.pick(lambda x: x.project.status == "cancelled", fatal=True)
            if f:
                f.raw["margin_pct"] = 0.0
                self.log("cancelled_zero_margin", f, "margin_pct", "discard", 0.0, "proyecto cancelado con margen 0,0")
        self.plant_versions()

    def plant_versions(self) -> None:
        rng = self.rng
        by_project: dict[int, list[BudgetFile]] = {}
        for f in self.files:
            by_project.setdefault(f.project.idx, []).append(f)
        singles = [fs[0] for fs in by_project.values() if len(fs) == 1 and fs[0].version.authority == "signed" and fs[0].project.status == "completed"
                   and fs[0].project.idx > 5 and fs[0].name not in self.used]
        for _ in range(self.n("version_same_authority")):
            if not singles:
                break
            v1 = singles.pop(rng.randrange(len(singles)))
            p = v1.project
            tasks = [{**t, "hours": quantize(t["hours"] * 1.05)} for t in v1.version.tasks]
            v2 = Version(2, "signed", v1.version.signed_at + timedelta(days=rng.randint(10, 40)), tasks, amount_for(rng, tasks))
            p.versions.append(v2)
            raw = render_budget(rng, p, v2)
            raw["client"]["name"] = v1.raw["client"]["name"]
            new = BudgetFile(file_name(p, v2), p, v2, raw)
            v1.is_latest = False
            self.files.append(new)
            self.used |= {v1.name, new.name}
            self.fatal.add(v1.name)
            self.log("version_same_authority", v1, "version", "discard", 1,
                     f"v1 y v2 ({new.name}) con la misma autoridad 'signed': se queda la última, esta se descarta")
        multi = [f for f in self.files if not f.is_latest and f.version.authority in ("draft", "proposal") and f.name not in self.used
                 and f.project.idx != 0]
        for _ in range(self.n("version_different_authority")):
            if not multi:
                break
            f = multi.pop(rng.randrange(len(multi)))
            self.used.add(f.name)
            self.log("version_different_authority", f, "authority", "repaired", f.version.authority,
                     "versión de menor autoridad que otra del mismo proyecto: gana la de mayor autoridad")

    # ---- blandos: reparables o con campo desconocido
    def plant_soft(self) -> None:
        rng = self.rng
        for name, value in (("currency_lower", "eur"), ("currency_symbol", "€")):
            for _ in range(self.n(name)):
                f = self.pick(lambda x: True, key="currency")
                if f:
                    f.raw["currency"] = value
                    self.log(name, f, "currency", "repaired", value)
        for name in ("date_dmy", "date_text"):
            for _ in range(self.n(name)):
                f = self.pick(lambda x: True, key="signed_at")
                if f:
                    d = f.version.signed_at
                    value = d.strftime("%d/%m/%Y") if name == "date_dmy" else f"{MONTHS[d.month - 1]} {d.day} {d.year}"
                    f.raw["signed_at"] = value
                    self.log(name, f, "signed_at", "repaired", value)
        for _ in range(self.n("amount_string")):
            f = self.pick(lambda x: isinstance(x.raw["total_amount"], int) and x.raw["total_amount"] > 0, key="total_amount")
            if f:
                f.raw["total_amount"] = str(f.raw["total_amount"])
                self.log("amount_string", f, "total_amount", "repaired", f.raw["total_amount"])
        for _ in range(self.n("placeholder_client_profile")):
            f = self.pick(lambda x: x.project.idx > 0, key="client_profile")
            if f:
                f.raw["client_profile"] = rng.choice(["N/A", "TBD"])
                self.log("placeholder_client_profile", f, "client_profile", "field_unknown", f.raw["client_profile"], "nulo disfrazado")
        self.plant_tasks()
        self.plant_risks()
        self.plant_pii()
        self.plant_inference()

    def plant_tasks(self) -> None:
        rng = self.rng
        for name in ("days_unit", "hours_comma"):
            for _ in range(self.n(name)):
                f = self.pick(lambda x: x.project.status == "completed")
                if not f:
                    continue
                p = rng.randrange(len(f.raw["phases"]))
                t = rng.randrange(len(f.raw["phases"][p]["tasks"]))
                task = f.raw["phases"][p]["tasks"][t]
                if task["unit"] != "hours" or not isinstance(task["quantity"], (int, float)):
                    continue
                hours = float(task["quantity"])
                if name == "days_unit":
                    task["quantity"] = f"{hours / 8:.1f}".replace(".", ",")
                    task["unit"] = "days"
                    self.log(name, f, f"phases[{p}].tasks[{t}].quantity", "repaired", task["quantity"], "días (8 h) con coma decimal")
                else:
                    task["quantity"] = f"{hours:.1f}".replace(".", ",")
                    self.log(name, f, f"phases[{p}].tasks[{t}].quantity", "repaired", task["quantity"], "horas con coma decimal")

    def plant_risks(self) -> None:
        actual = lambda x: x.version.authority == "actual" and x.project.status == "completed"  # noqa: E731
        for _ in range(self.n("materialized_risks_empty")):
            f = self.pick(lambda x: actual(x) and x.raw.get("materialized_risks") == [], key="materialized_risks")
            if f:
                self.log("materialized_risks_empty", f, "materialized_risks", "repaired", [], "[] = ningún riesgo materializado")
        for name, value, dest in (("materialized_risks_na", ["N/A"], "field_unknown"), ("materialized_risks_null", None, "field_unknown")):
            for _ in range(self.n(name)):
                f = self.pick(actual, key="materialized_risks")
                if f:
                    f.raw["materialized_risks"] = list(value) if value else None
                    self.log(name, f, "materialized_risks", dest, value, "desconocido, no ninguno")

    def plant_pii(self) -> None:
        rng = self.rng
        used_names = {s["name"] for s in SEEDED}

        def stranger() -> str:
            while True:
                name = f"{rng.choice(FIRST_NAMES)} {rng.choice(SURNAMES)}"
                if name not in used_names:
                    return name

        for _ in range(self.n("pii_person_name")):
            f = self.pick(lambda x: x.project.idx > 0)
            if f:
                name = stranger()
                f.raw["summary"] += f" Reunión inicial con {name}, responsable de sistemas."
                self.log("pii_person_name", f, "summary", "pii_removed", name)
        for _ in range(self.n("pii_email")):
            f = self.pick(lambda x: x.project.idx > 0)
            if f:
                person = stranger()
                email = f"{slug(person)}@{slug(f.project.client.name).replace('.', '')[:10]}.test"
                f.raw["assumptions"].append(f"Las dudas funcionales se envían a {email}.")
                self.log("pii_email", f, f"assumptions[{len(f.raw['assumptions']) - 1}]", "pii_removed", email)
        for _ in range(self.n("pii_phone")):
            f = self.pick(lambda x: x.project.idx > 0)
            if f:
                phone = spanish_phone(rng)
                f.raw["summary"] += f" Teléfono de contacto: {phone}."
                self.log("pii_phone", f, "summary", "pii_removed", phone)
        for _ in range(self.n("pii_dni")):
            f = self.pick(lambda x: x.project.idx > 0)
            if f:
                dni = dni_for(rng.randint(10_000_000, 79_999_999))
                f.raw["summary"] += f" El firmante actúa con DNI {dni}."
                self.log("pii_dni", f, "summary", "pii_removed", dni)
        for _ in range(self.n("pii_client_code")):
            f = self.pick(lambda x: x.project.idx > 0)
            if f:
                code = f.raw["client"]["code"]
                f.raw["summary"] += f" Referencia de cliente {code}."
                self.log("pii_client_code", f, "summary", "pii_removed", code)

    def plant_inference(self) -> None:
        counts: dict[tuple[str, int], int] = {}
        for p in self.projects:
            counts[(p.sector, p.year)] = counts.get((p.sector, p.year), 0) + 1
        for _ in range(self.n("client_profile_inference")):
            f = self.pick(lambda x: counts[(x.project.sector, x.project.year)] == 1 and x.project.idx > 0 and x.project.client.kind == "company",
                          key="client_profile")
            if not f:
                continue
            town = self.rng.choice(["Soria", "Teruel", "Cuenca", "Zamora", "Huesca"])
            sector_label = SECTORS[f.project.sector]["label"]
            size = self.rng.randint(8, 40)
            profile = f"Única empresa de {sector_label} de {town} con {size} empleados, cliente nuevo en {f.project.year}"
            f.raw["client_profile"] = profile
            self.log("client_profile_inference", f, "client_profile", "pii_removed", profile,
                     f"combinación única sector={f.project.sector}, año={f.project.year}, tamaño={size}: identificable por inferencia")


# --------------------------------------------------------------------------- transcripciones
def constraint_of(p: Project) -> str:
    options = SECTORS[p.sector]["constraints"] if p.sector in SECTORS else ["certificación de seguridad", "trazabilidad documental"]
    return next((c for c in options if c in p.summary), options[0])


def need_phrase(p: Project) -> str:
    return TYPE_NEED[p.ptype].format(obj=p.obj)


def tagged_transcript(rng: random.Random, p: Project, tid: str, when: date, staff: tuple[str, str], seeded_extra: str | None) -> str:
    sales, tech = staff
    cn = p.client.contact_name
    users = rng.choice([20, 50, 120, 300, 800, 2000])
    tech_list = ", ".join(p.technologies[:3])
    constraint = constraint_of(p)
    team = sum(m["count"] for m in p.team)
    lines = [
        (sales, "comercial", rng.choice(["Buenos días, gracias por reservar este rato. Empecemos por entender qué necesitáis.",
                                         f"Hola a todos. Vamos a repasar el alcance de {p.obj} para poder preparar una propuesta."])),
        (cn, "cliente", f"{p.profile}. Necesitamos {need_phrase(p)}."),
        (tech, "responsable técnico", rng.choice(["¿Cuántos usuarios lo van a usar y con qué frecuencia?",
                                         "¿Qué sistemas tenéis hoy y cuáles hay que mantener?"])),
        (cn, "cliente", f"Calculamos unos {users} usuarios, la mayoría a diario. Nos gustaría tenerlo en unas {p.weeks[0]} a {p.weeks[1]} semanas."),
        (tech, "responsable técnico", f"Pensamos en {tech_list}. ¿Hay alguna restricción técnica?"),
        (cn, "cliente", f"Sí: {constraint}."),
        (sales, "comercial", f"Con eso podemos plantear un equipo de {team} personas y enviaros la propuesta esta semana."),
    ]
    if seeded_extra:
        lines.append((seeded_extra, "cliente", "Yo también estaré en las demos, así que contad conmigo."))
    lines += [
        (cn, "cliente", f"Perfecto. Mi correo es {p.client.contact_email} y mi teléfono {p.client.contact_phone}."),
        (sales, "comercial", "Genial, quedamos así. Gracias a todos."),
    ]
    clock = rng.randint(5, 20)
    out = [f"# {tid} · {p.sector} · {when.isoformat()}", ""]
    for who, role, text in lines:
        out.append(f"[{clock // 3600:02d}:{clock % 3600 // 60:02d}:{clock % 60:02d}] {who} ({role}): {text}")
        clock += rng.randint(20, 90)
    return "\n".join(out) + "\n"


def legacy_transcript(rng: random.Random, p: Project, tid: str, when: date, staff: tuple[str, str]) -> str:
    sales, tech = staff
    cn = p.client.contact_name
    team = sum(m["count"] for m in p.team)
    constraint = constraint_of(p)
    paragraphs = [
        f"Reunión de toma de requisitos con {cn}, de {p.variant}. Por parte de la agencia asisten {sales} y {tech}.",
        f"{cn} explica que {p.profile.lower()} y que necesitan {need_phrase(p)}. Todavía no tienen nada definido en cuanto a diseño.",
        f"{tech} pregunta por los sistemas actuales. El cliente indica que hay que respetar {constraint} y que el plazo deseado es de "
        f"{p.weeks[0]} a {p.weeks[1]} semanas. Se barajan {', '.join(p.technologies[:3])}.",
        f"{sales} propone un equipo de {team} personas y se compromete a enviar la propuesta en pocos días. "
        f"Datos de contacto del cliente: {p.client.contact_email}, teléfono {p.client.contact_phone}.",
    ]
    return f"# {tid} · {p.sector} · {when.isoformat()}\n\n" + "\n\n".join(paragraphs) + "\n"


def build_transcripts(rng: random.Random, projects: list[Project], small: bool, uncovered_clients: dict[str, Client]) -> list[Transcript]:
    transcripts: list[Transcript] = []
    seeded_names = [s["name"] for s in SEEDED]
    for p in projects:
        when = p.first_date - timedelta(days=rng.randint(14, 40))
        tid = f"TR-{when.year}-{p.idx + 1:04d}"
        similar = [q for q in projects if q.idx != p.idx and q.sector == p.sector and q.status == "completed"]
        same_type = [q for q in similar if q.ptype == p.ptype]
        extra = rng.choice([0, 0, 1, 2])
        related = rng.sample(same_type, min(extra, len(same_type)))
        related += rng.sample([q for q in similar if q not in related], max(0, min(extra - len(related), len(similar) - len(related))))
        relevant = [p.budget_id] + [q.budget_id for q in related]
        legacy = when.year < 2024 and (rng.random() < 0.33 or (small and p.idx == 1))
        staff = (rng.choice(AGENCY_SALES), rng.choice(AGENCY_TECH))
        extra_person = rng.choice(seeded_names) if rng.random() < 0.05 and p.client.contact_name not in seeded_names else None
        text = legacy_transcript(rng, p, tid, when, staff) if legacy else tagged_transcript(rng, p, tid, when, staff, extra_person)
        transcripts.append(Transcript(tid, p.sector, when, text, relevant, legacy, p))
        p.transcript_ids.append(tid)
        for q in related:
            q.transcript_ids.append(tid)
    for k, (sector, data) in enumerate(UNCOVERED_SECTORS.items()):
        for j in range(3 if k == 0 else 2):
            client = uncovered_clients[sector]
            obj = data["objs"][j % 2]
            ptype = TYPES[(k * 3 + j) % 8]
            when = date(rng.choice([2022, 2024, 2025]), rng.randint(2, 11), rng.randint(1, 28))
            idx = len(projects) + len(transcripts) - len(projects) + 1
            tid = f"TR-{when.year}-{idx:04d}"
            fake = Project(idx=idx, year=when.year, sector=sector, ptype=ptype, obj=obj, title="", client=client, variant=client.name,
                           summary=f"Condicionante principal: {rng.choice(['certificación de seguridad', 'trazabilidad documental'])}.",
                           technologies=rng.sample(TYPE_TECHS[ptype], 2), team=[{"role": "fullstack", "count": 3, "dedication": 1}],
                           weeks=(10, 14), assumptions=[], risks=[], status="completed", margin=0.0, payment="", notes="",
                           profile=client.profile)
            fake.budget_id = ""
            staff = (rng.choice(AGENCY_SALES), rng.choice(AGENCY_TECH))
            legacy = when.year < 2024
            text = legacy_transcript(rng, fake, tid, when, staff) if legacy else tagged_transcript(rng, fake, tid, when, staff, None)
            transcripts.append(Transcript(tid, sector, when, text, [], legacy, None))
    return transcripts


# --------------------------------------------------------------------------- generación
def build_corpus(seed: int = DEFAULT_SEED, small: bool = False) -> Corpus:
    rng = random.Random(seed)
    clients = build_clients(rng)
    projects = make_projects(rng, small, clients)
    files: list[BudgetFile] = []
    for p in projects:
        for v in p.versions:
            files.append(BudgetFile(file_name(p, v), p, v, render_budget(rng, p, v)))
    for f in files:
        f.is_latest = f.version.number == max(v.number for v in f.project.versions)
    uncovered_clients = {}
    for k, (sector, data) in enumerate(UNCOVERED_SECTORS.items()):
        name = data["company"]
        contact = f"{rng.choice(FIRST_NAMES)} {rng.choice(SURNAMES)}"
        email = f"{slug(contact)}@{slug(name)[:8].replace('.', '')}.test"
        profile = f"Empresa del sector {data['label']} con {rng.randint(50, 400)} empleados"
        uncovered_clients[sector] = Client(f"{sector}:0", name, "company", f"CLI-{9000 + k}", contact, email, spanish_phone(rng), [name],
                                           profile, sector)
    transcripts = build_transcripts(rng, projects, small, uncovered_clients)
    planter = Planter(rng, files, projects, small)
    planter.plant_fatal()
    planter.plant_soft()
    plant_seeded_mentions(rng, files, small)
    for f in files:
        f.raw["related_transcript_ids"] = list(f.project.transcript_ids)
    return Corpus(seed, small, projects, files, transcripts, planter.defects, list(UNCOVERED_SECTORS), clients)


def plant_seeded_mentions(rng: random.Random, files: list[BudgetFile], small: bool) -> None:
    """Las personas sembradas también aparecen en las notas internas de presupuestos ajenos (campo minimizado)."""
    for s in SEEDED:
        pool = [f for f in files if f.project.client.contact_name != s["name"] and f.project.idx > 0 and f.is_latest]
        for f in rng.sample(pool, 1 if small else 3):
            f.raw["internal_notes"] = f"Contacto recomendado por {s['name']}."


# --------------------------------------------------------------------------- escritura
def dump_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def dump_yaml(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=140), encoding="utf-8")


def hours_stats(corpus: Corpus) -> dict:
    signed = sorted(next(v for v in p.versions if v.authority == "signed").total_hours
                    for p in corpus.projects if p.status == "completed" and any(v.authority == "signed" for v in p.versions))
    q = statistics.quantiles(signed, n=10) if len(signed) >= 10 else [signed[-1]] * 9
    over = [v.overrun for p in corpus.projects for v in p.versions if v.overrun is not None]
    return {
        "projects_measured": len(signed), "hours_median": round(statistics.median(signed), 1), "hours_p90": round(q[8], 1),
        "hours_min": min(signed), "hours_max": max(signed),
        "overrun_mean": round(statistics.mean(over), 3) if over else None, "overrun_min": round(min(over), 3) if over else None,
        "overrun_max": round(max(over), 3) if over else None, "actual_versions": len(over),
        "team_min": min(sum(m["count"] for m in p.team) for p in corpus.projects),
        "team_max": max(sum(m["count"] for m in p.team) for p in corpus.projects),
        "weeks_min": min(p.weeks[0] for p in corpus.projects), "weeks_max": max(p.weeks[1] for p in corpus.projects),
    }


def write_budgets(corpus: Corpus, out: Path) -> None:
    for f in corpus.files:
        dump_json(out / "historical_budgets" / f.name, f.raw)


def write_transcripts(corpus: Corpus, out: Path) -> None:
    folder = out / "meeting_transcripts"
    folder.mkdir(parents=True, exist_ok=True)
    for t in corpus.transcripts:
        (folder / f"{t.tid}.txt").write_text(t.text, encoding="utf-8")


def write_golden(corpus: Corpus, out: Path) -> None:
    queries = [{"transcript_id": t.tid, "relevant_budget_ids": t.relevant, "sector": t.sector} for t in corpus.transcripts if t.project]
    ooc = [{"transcript_id": t.tid, "relevant_budget_ids": [], "sector": t.sector} for t in corpus.transcripts if not t.project]
    dump_yaml(out / "retrieval_golden.yaml", {"version": 1, "seed": corpus.seed, "queries": queries, "out_of_coverage": ooc})


def seeded_report(corpus: Corpus, out: Path) -> list[dict]:
    texts: dict[str, str] = {}
    for f in sorted((out / "historical_budgets").glob("*.json")):
        texts[f"historical_budgets/{f.name}"] = f.read_text(encoding="utf-8")
    for f in sorted((out / "meeting_transcripts").glob("*.txt")):
        texts[f"meeting_transcripts/{f.name}"] = f.read_text(encoding="utf-8")
    people = []
    for s in SEEDED:
        needles = [x for x in (s["name"], s["email"], s["phone"], s["dni"]) if x]
        files = [name for name, text in texts.items() if any(n in text for n in needles)]
        people.append({"key": s["key"], "name": s["name"], "email": s["email"], "phone": s["phone"], "dni": s["dni"],
                       "identifiers": needles, "files": files})
    dump_yaml(out / "seeded_people.yaml", {"people": people})
    return people


def write_docx(corpus: Corpus, out: Path, rng: random.Random) -> list[str]:
    from docx import Document

    count = 4 if corpus.small else 30
    candidates = [p for p in corpus.projects if p.status != "in_progress" and p.idx > 0]
    chosen = rng.sample(candidates, min(count, len(candidates)))
    folder = out / "proposals_docx"
    folder.mkdir(parents=True, exist_ok=True)
    names = []
    for p in sorted(chosen, key=lambda x: x.idx):
        version = next((v for v in p.versions if v.authority == "signed"), p.versions[-1])
        doc = Document()
        doc.add_heading(f"Propuesta: {p.title}", 0)
        doc.add_paragraph(f"Preparada para {p.variant} ({p.client.contact_name}). Referencia {p.budget_id}.")
        doc.add_heading("Alcance", 1)
        doc.add_paragraph(p.summary)
        for ph in dict.fromkeys(t["phase"] for t in version.tasks):
            doc.add_paragraph(f"Fase {ph}", style="List Bullet")
        doc.add_heading("Entregables", 1)
        for t in version.tasks:
            doc.add_paragraph(f"{t['name']} ({fmt_hours(t['hours'])} h)", style="List Bullet")
        doc.add_heading("Cronograma", 1)
        team_size = sum(m["count"] for m in p.team)
        doc.add_paragraph(f"Duración estimada: entre {p.weeks[0]} y {p.weeks[1]} semanas, con un equipo de {team_size} personas.")
        doc.add_heading("Riesgos", 1)
        for r in p.risks:
            doc.add_paragraph(r, style="List Bullet")
        cp = doc.core_properties
        cp.created = cp.modified = datetime(2024, 1, 1)
        cp.author = cp.last_modified_by = "Agencia"
        cp.title = p.title
        name = f"PROP-{p.budget_id[7:]}.docx"
        doc.save(folder / name)
        names.append(name)
    return names


def scanned_pdf() -> bytes:
    """PDF de una página con solo gráficos (sin objetos de texto): lo que da un escaneo sin OCR."""
    content = b"q 0.93 g 40 40 515 760 re f Q 0 G 60 700 m 520 700 l S 60 650 m 520 650 l S 60 600 m 400 600 l S"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << >> >>",
        f"<< /Length {len(content)} >>stream\n".encode() + content + b"\nendstream",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for number, payload in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + payload + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def write_pdfs(corpus: Corpus, out: Path, rng: random.Random) -> list[dict]:
    count = 3 if corpus.small else 10
    candidates = [p for p in corpus.projects if p.status == "completed" and p.idx > 0]
    chosen = sorted(rng.sample(candidates, min(count, len(candidates))), key=lambda x: x.idx)
    folder = out / "signed_contracts_pdf"
    folder.mkdir(parents=True, exist_ok=True)
    entries = []
    for n, p in enumerate(chosen):
        version = next((v for v in p.versions if v.authority == "signed"), p.versions[-1])
        header = (f"CONTRATO DE PRESTACION DE SERVICIOS {p.budget_id}\n\nEn Madrid, a {version.signed_at.isoformat()}.\n\n"
                  f"REUNIDOS: la Agencia y {p.variant}, representada por {p.client.contact_name}"
                  f"{', con DNI ' + p.client.dni if p.client.dni else ''}.\n\n"
                  f"OBJETO: {p.title}. {p.summary}\n\nPRECIO: {version.total_amount} EUR (IVA no incluido). Pago a {p.payment}.\n")
        if n == count - 1:
            kind, name, text = "scanned", f"CONTRATO-{p.budget_id[7:]}-escaneado.pdf", ""
        elif n == count - 2:
            rows = "\n".join(f"{t['phase']} | {t['name']} | {t['role']} | {fmt_hours(t['hours'])} h | "
                             f"{t['hours'] * RATE_CARD[t['role']]['rate_eur_hour']} EUR" for t in version.tasks)
            kind, name = "digital_with_tables", f"CONTRATO-{p.budget_id[7:]}.pdf"
            text = header + "\nANEXO I. DESGLOSE\nFase | Tarea | Rol | Horas | Importe\n" + rows + "\n"
        else:
            kind, name = "digital", f"CONTRATO-{p.budget_id[7:]}.pdf"
            text = header + "\nCLAUSULAS: confidencialidad, propiedad intelectual y protección de datos conforme al RGPD.\nFirmado: ambas partes.\n"
        (folder / name).write_bytes(scanned_pdf() if kind == "scanned" else text_pdf(text))
        entries.append({"file": f"signed_contracts_pdf/{name}", "pdf_class": kind, "budget_id": p.budget_id, "should_reject": kind == "scanned"})
    return entries


def write_rate_cards(out: Path) -> list[dict]:
    from openpyxl import Workbook

    folder = out / "rate_cards"
    folder.mkdir(parents=True, exist_ok=True)
    entries = []
    for year, factor in ((2023, 0.88), (2024, 0.94), (2025, 1.0)):
        wb = Workbook()
        ws = wb.active
        ws.title = "tarifas"
        ws.append(["role", "rate_eur_hour", "min", "max"])
        for role, rates in RATE_CARD.items():
            ws.append([role] + [round(rates[k] * factor) for k in ("rate_eur_hour", "min_eur_hour", "max_eur_hour")])
        ws["F1"], ws["G1"] = "valid_from", date(year, 1, 1)
        wb.properties.created = wb.properties.modified = datetime(2024, 1, 1)
        wb.properties.creator = wb.properties.lastModifiedBy = "Agencia"
        wb.save(folder / f"rate_card_{year}.xlsx")
        entries.append({"file": f"rate_cards/rate_card_{year}.xlsx", "valid_from": f"{year}-01-01", "current": year == 2025})
    return entries


def write_corpus(corpus: Corpus, out: Path) -> dict:
    rng = random.Random(corpus.seed + 1000)  # flujo aparte: los formatos binarios no alteran los JSON
    out.mkdir(parents=True, exist_ok=True)
    write_budgets(corpus, out)
    write_transcripts(corpus, out)
    write_golden(corpus, out)
    people = seeded_report(corpus, out)
    docx_names = write_docx(corpus, out, rng)
    pdfs = write_pdfs(corpus, out, rng)
    cards = write_rate_cards(out)
    defects = list(corpus.defects)
    for pdf in pdfs:
        if pdf["should_reject"]:
            defects.append({"defect": "scanned_pdf", "file": pdf["file"], "field": "content", "expected_destination": "quarantine",
                            "value": None, "detail": "PDF escaneado sin capa de texto: se rechaza (sin OCR)"})
    for card in cards:
        if not card["current"]:
            defects.append({"defect": "expired_rate_card", "file": card["file"], "field": "valid_from", "expected_destination": "discard",
                            "value": card["valid_from"], "detail": "tarifa caducada: se excluye con motivo"})
    per_sector = {s: len({p.budget_id for p in corpus.projects if p.sector == s}) for s in SECTORS}
    counts: dict[str, int] = {}
    for d in defects:
        counts[d["defect"]] = counts.get(d["defect"], 0) + 1
    manifest = {
        "seed": corpus.seed, "small": corpus.small,
        "counts": {
            "projects": len(corpus.projects), "historical_budgets_files": len(corpus.files), "meeting_transcripts": len(corpus.transcripts),
            "transcripts_legacy": sum(t.legacy for t in corpus.transcripts), "proposals_docx": len(docx_names),
            "signed_contracts_pdf": len(pdfs), "rate_cards": len(cards),
            "status": {s: sum(p.status == s for p in corpus.projects) for s in ("completed", "cancelled", "in_progress")},
            "by_type": {t: sum(p.ptype == t for p in corpus.projects) for t in TYPES},
        },
        "sectors_covered": per_sector, "sectors_uncovered": corpus.uncovered, "hours_stats": hours_stats(corpus),
        "role_aliases": ROLE_ALIASES, "defect_counts": counts, "defects": defects, "pdfs": pdfs, "rate_cards": cards,
        "seeded_people": [{"key": p["key"], "files": p["files"]} for p in people],
    }
    dump_json(out / "manifest.json", manifest)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--small", action="store_true", help="unos 15 proyectos, para tests")
    args = parser.parse_args(argv)
    corpus = build_corpus(args.seed, args.small)
    manifest = write_corpus(corpus, args.out)
    print(json.dumps({"counts": manifest["counts"], "hours_stats": manifest["hours_stats"], "defect_counts": manifest["defect_counts"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
