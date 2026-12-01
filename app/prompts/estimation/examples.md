===== ESTIMACIÓN DE REFERENCIA 1 =====
### Plataforma web de inventario
Sector: saas. Perfil del cliente: SaaS B2B de logística, unos 200 almacenes.

El cliente necesita una plataforma web para gestionar stock por almacén, con roles de operario y supervisor, alertas de rotura y un panel de métricas. El diseño de pantallas todavía no existe.

#### Desglose
| Tarea | Fase | Rol | Horas |
| --- | --- | --- | --- |
| Diseño UI | Diseño | ux_ui | 40 |
| API de inventario | Backend | backend | 60 |
| Roles y acceso | Backend | backend | 20 |
| Panel de métricas | Frontend | frontend | 30 |
| Pruebas | Calidad | qa | 25 |

**Total: 175 horas, 9.575 EUR**

#### Equipo
2 fullstack (completa), 1 ux_ui (50%)

#### Duración
6-8 semanas

#### Supuestos
- Un solo idioma y una sola divisa.
- El cliente aporta el catálogo inicial en CSV.

#### Riesgos
- Las reglas de reserva de stock pueden crecer durante el desarrollo.

===== ESTIMACIÓN DE REFERENCIA 2 =====
### App móvil de reservas
Sector: movil. Perfil del cliente: cadena de clínicas, 12 centros.

el cliente ([email], [teléfono]) quiere una app iOS y Android para reservar cita, con recordatorios y un calendario para el personal. El pago en la app queda fuera de esta fase.

#### Desglose
| Tarea | Fase | Rol | Horas |
| --- | --- | --- | --- |
| Flujos de reserva | Diseño | ux_ui | 20 |
| App cliente | Frontend | frontend | 50 |
| API de citas | Backend | backend | 40 |
| Notificaciones | Backend | backend | 15 |
| Pruebas en dispositivos | Calidad | qa | 20 |

**Total: 145 horas, 7.950 EUR**

#### Equipo
1 frontend (completa), 1 backend (completa), 1 ux_ui (40%)

#### Duración
7-9 semanas

#### Supuestos
- Una sola marca y un solo huso horario.
- El centro ya tiene los huecos de agenda en su sistema actual, que exporta CSV.

#### Riesgos
- Publicar en las dos tiendas puede añadir una semana de revisión.

===== ESTIMACIÓN DE REFERENCIA 3 =====
### Integración de pedidos con el ERP
Sector: integracion. Perfil del cliente: distribución, unos 5.000 pedidos al mes.

Hay que sincronizar pedidos de la tienda online con el ERP por API, con reintentos, un panel de errores y una conciliación diaria. La tienda ya existe y no se rediseña.

#### Desglose
| Tarea | Fase | Rol | Horas |
| --- | --- | --- | --- |
| Conector de pedidos | Backend | backend | 45 |
| Reintentos y cola | Backend | backend | 25 |
| Panel de incidencias | Frontend | frontend | 20 |
| Conciliación | Backend | backend | 20 |
| Pruebas de contrato | Calidad | qa | 15 |

**Total: 125 horas, 7.175 EUR**

#### Equipo
1 backend (completa), 1 frontend (50%)

#### Duración
5-7 semanas

#### Supuestos
- El ERP expone una API documentada y un entorno de pruebas.

#### Riesgos
- La API del ERP limita a 60 peticiones por minuto.

===== ESTIMACIÓN DE REFERENCIA 4 =====
### Portal interno de vacaciones
Sector: interno. Perfil del cliente: aplicación interna, 800 empleados.

Portal para solicitar vacaciones, con aprobación del responsable, calendario de equipo y un export mensual a nóminas. Solo escritorio y usuarios internos.

#### Desglose
| Tarea | Fase | Rol | Horas |
| --- | --- | --- | --- |
| Flujos de aprobación | Diseño | ux_ui | 15 |
| Solicitudes y saldo | Backend | backend | 35 |
| Calendario | Frontend | frontend | 25 |
| Export a nóminas | Backend | backend | 15 |
| Pruebas | Calidad | qa | 10 |

**Total: 100 horas, 5.575 EUR**

#### Equipo
1 fullstack (completa), 1 qa (30%)

#### Duración
4-6 semanas

#### Supuestos
- El directorio de empleados llega por CSV semanal.

#### Riesgos
- Las reglas de convenio pueden pedir más tipos de ausencia.

===== ESTIMACIÓN DE REFERENCIA 5 =====
### Tienda online con catálogo propio
Sector: ecommerce. Perfil del cliente: e-commerce de mobiliario, unos 50.000 usuarios al mes.

Catálogo, ficha de producto, carrito y checkout con un proveedor de pago ya contratado. Hace falta un buscador con filtros y un área de cliente con pedidos. El diseño visual llega en Figma.

#### Desglose
| Tarea | Fase | Rol | Horas |
| --- | --- | --- | --- |
| Maquetación del catálogo | Frontend | frontend | 40 |
| Carrito y checkout | Frontend | frontend | 35 |
| API de catálogo y pedidos | Backend | backend | 55 |
| Pago | Backend | backend | 20 |
| Búsqueda | Backend | backend | 20 |
| Pruebas de compra | Calidad | qa | 20 |

**Total: 190 horas, 10.725 EUR**

#### Equipo
1 frontend (completa), 1 backend (completa), 1 qa (50%)

#### Duración
8-10 semanas

#### Supuestos
- El proveedor de pago ofrece un entorno sandbox.
- Un solo país de envío en esta fase.

#### Riesgos
- Las promociones avanzadas quedan fuera y suelen pedir hueco después.

===== FIN DE ESTIMACIONES DE REFERENCIA =====