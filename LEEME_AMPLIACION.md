# EcoRoute · ampliación del prototipo

## Inicio en Windows

Abre PowerShell dentro de esta carpeta. Si ya tienes el entorno virtual, actívalo; si no existe, créalo:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app_complete:app --host 127.0.0.1 --port 8000
```

Abre **http://127.0.0.1:8000/dashboard/**. También puedes usar `INICIAR_ECOROUTE_COMPLETO.bat` una vez instaladas las dependencias. No ejecutes simultáneamente el servidor original en el mismo puerto.

El inicio original `python -m uvicorn app:app --reload` sigue disponible, con el comportamiento anterior. La interfaz nueva necesita `app_complete:app`. No se requiere Node, React ni claves de servicios externos.

## Demostración

1. Deja las seis paradas de ejemplo y tres camiones. Estas paradas y cargas son ficticias.
2. Pulsa **Planificar y comparar**. Los datos de la red y el historial se guardan localmente.
3. Alterna entre ruta base y replanificación. Observa distancia, tiempos, cargas y orden de paradas por unidad.
4. Pulsa **Simular recorrido**. La animación incluye viaje y servicio; permite pausar, reiniciar y cambiar velocidad.
5. **Tráfico durante el recorrido**: con la casilla **Congestión automática** activa, mientras avanzan los camiones aparecen hasta 5 congestiones aleatorias. También puedes pulsar **🚧 Tráfico aleatorio ahora**. Cada congestión se coloca sobre el siguiente tramo de un camión elegido al azar. El sistema recalcula sin detener la simulación: el tramo en curso se conserva y el cambio aplica desde la siguiente parada. En el mapa, la zona más reciente parpadea, el camión afectado se resalta y las líneas punteadas muestran el trayecto anterior. La bitácora bajo el mapa indica la unidad, la hora simulada y el tiempo de viaje sin recalcular contra el recalculado. Las congestiones se acumulan (máx. 10 por recorrido).
6. Exporta el resultado JSON y recupera jornadas desde el historial.

Las coordenadas, demanda en kg y tiempo de servicio por parada se editan en el JSON. Cada ID debe ser único y no puede ser `DEPOT`. Capacidad vacía significa que no se impone límite; no significa que se haya validado la capacidad real. La carga no se descarga durante la jornada: sólo se regresa al depósito al finalizar. Se admiten hasta 30 paradas y tres camiones para acotar el costo computacional.

## Implementación añadida

- `app_complete.py`: registra las rutas nuevas y sirve el dashboard, reutilizando la aplicación original.
- `extension/engine.py`: Dijkstra por trayecto; selección de arista paralela consistente con su costo, geometría vial y métricas; asignación de paradas con capacidad opcional, servicio y retorno; recálculo de pendientes.
- `extension/api.py`: validación, planificación, eventos, historial SQLite y red vial.
- `extension/network.py`: copia acotada de la red de estudio, independiente de la red original.
- `extension/data/cuauhtemoc.graphml`: red preparada para iniciar sin descargar mapas.
- `extension/static/index.html`: interfaz autónoma, mapa SVG de la red real y simulación de las tres unidades. No necesita conexión para teselas ni recursos CDN.
- `extension/tests/`: pruebas de rutas, capacidad, conectividad, eventos y API.
- `extension/prepare_network.py`: recuperación opcional desde la caché Overpass original si falta el GraphML original. No reemplaza grafos existentes.
- `VERIFICACION_AMPLIACION.json`: integridad de archivos originales y resultados verificados.

Los archivos originales se mantienen byte por byte. Los entornos virtuales y directorios de dependencias de la computadora de origen no se distribuyen: deben instalarse con `requirements.txt` en tu equipo. No copies un entorno virtual de otro sistema operativo.

## Endpoints nuevos

| Método | Ruta | Propósito |
|---|---|---|
| POST | `/api/v1/plans` | Asigna y ordena paradas; calcula escenario base y opcionalmente congestionado |
| GET | `/api/v1/plans` | Últimos 50 planes, del más reciente al más antiguo |
| GET | `/api/v1/plans/{id}` | Recupera resultado, configuración y métricas |
| POST | `/api/v1/events` | Recalcula pendientes desde el siguiente punto seguro, conservando asignaciones |
| GET | `/api/v1/network` | Geometrías viales para el mapa |

Contratos completos y ejemplos de campos: **http://127.0.0.1:8000/docs**.

El historial se crea en `extension/runs.sqlite3`. El paquete no contiene las jornadas de las pruebas. Para respaldar tus jornadas, detén el servidor y copia ese archivo, o exporta cada resultado JSON desde el dashboard.

## Criterio técnico y límites de la investigación

Dijkstra encuentra el camino de menor tiempo para los pesos proporcionados entre dos nodos. **No resuelve por sí solo el problema de asignación y orden global de recolección**. Aquí se utiliza una heurística determinista que elige la siguiente asignación por hora de terminación candidata. En el recálculo durante el recorrido, para cada unidad se comparan dos opciones bajo la congestión, mantener el orden de paradas con desvío por Dijkstra o reordenar por vecino más cercano, y se elige la de menor tiempo. Así el recálculo de cada unidad nunca empeora frente a seguir sus trayectos anteriores. No se afirma óptimo global ni se garantiza que cada recálculo mejore el tiempo total.

La comparación inicial evalúa exactamente las aristas del plan original bajo congestión y contrasta ese tiempo con el plan recalculado bajo la misma congestión. Una diferencia negativa indica que la heurística empeoró el total. Los tiempos de servicio se incluyen en el fin de jornada; la comparación de viaje excluye servicio. Las métricas de distancia/tiempo de la extensión usan las mismas aristas elegidas por el algoritmo, incluidas aristas paralelas. Los endpoints antiguos conservan sus métricas originales.

El tráfico penaliza tiempo estimado en aristas cuyo punto medio entre nodos cae dentro del radio. Es una aproximación espacial: no intersecta exactamente toda la geometría de la calle y no usa tráfico real. La animación interpola posiciones dentro de cada trayecto; no es telemetría GPS. Los puntos se ajustan a nodos viales a un máximo de 500 m, por lo que debe verificarse el acceso real a cada parada.

Se rechazan puntos sin ida y vuelta al depósito, datos inválidos, IDs repetidos o asignaciones que la heurística no puede completar con la capacidad indicada. Un fallo de asignación con capacidad **no demuestra inviabilidad matemática**. No se modelan ventanas horarias, múltiples descargas, restricciones de giro, alturas, pesos de camiones, cierre total de calles o cobertura de cada calle. El modelo atiende puntos de recolección; el alcance de recolección por calles completas requeriría otro modelo.

La red de la extensión se acota con el polígono de Cuauhtémoc de la caché incluida; conserva aristas de borde para conectividad. El GraphML original incluye un área mucho mayor. Las nuevas rutas no alteran esa red ni el comportamiento original. Los datos OSM pueden no reflejar cambios recientes. © OpenStreetMap contributors, ODbL.

Este es un prototipo académico local. Quedan por realizar la validación con puntos/cargas reales, revisión de los asesores y evaluación experimental repetida para la tesina. La implementación no equivale por sí sola al 100% de la titulación.

## Verificación reproducible

```powershell
python -m pip install -r extension/requirements-test.txt
python -m pytest -q tests extension/tests
```

Se verifican selección de aristas paralelas, penalización de tráfico sin mutar el grafo, cobertura única, capacidad, retorno, servicio, desconexión, recálculo, persistencia, validación, dashboard y salud del backend original. La red preparada permite trabajar sin Internet después de instalar las dependencias.

## Usuarios, roles y catálogos

Al abrir el dashboard por primera vez se pide **crear el primer administrativo**. Después todo requiere iniciar sesión.

| Rol | Puede |
|---|---|
| Administrativo | Dar de alta, editar y eliminar puntos de recolección, camiones y usuarios; planificar, simular, aplicar eventos y **enviar la ruta a los conductores** |
| Conductor | Ver sólo el mapa con la ruta del camión que tiene asignado (paradas numeradas en orden) |

Flujo de trabajo:

1. **Usuarios**: crea las cuentas de conductores (y otros administrativos).
2. **Camiones**: registra cada unidad con su capacidad (opcional) y su conductor. Un conductor maneja como máximo un camión.
3. **Puntos de recolección**: registra cada punto con código, nombre, dirección (puedes buscarla con Nominatim), demanda y tiempo de servicio. Marca uno como **depósito** (salida y regreso de los camiones; sólo puede haber uno). Con el catálogo vacío aparece un botón para cargar un depósito y 6 puntos de ejemplo.
4. **Planificación**: no se configura nada. **Generar rutas** usa el depósito, todos los puntos activos (máx. 30) y los camiones activos con conductor (máx. 3). Para dejar fuera un punto o camión en una jornada, desactívalo. La capacidad de cada camión se respeta por separado. La congestión simulada es opcional y está plegada bajo el resumen.
5. Pulsa **Enviar escenario mostrado a conductores**. Cada conductor ve la ruta de su camión del último plan enviado que lo incluya. Si se reasigna el camión a otro conductor, el nuevo conductor ve esa ruta.

Datos: `extension/ecoroute.sqlite3` (usuarios, sesiones, camiones, puntos, envíos) y `extension/runs.sqlite3` (planes). Las contraseñas se guardan cifradas (PBKDF2-SHA256); las sesiones duran 12 horas.

Endpoints nuevos: `/api/v1/auth/{status,setup,login,logout,me}`, `/api/v1/users`, `/api/v1/points`, `/api/v1/trucks` (GET/POST, PUT/DELETE con `/{id}`), `POST /api/v1/plans/from-catalog` (genera el plan desde los catálogos), `POST /api/v1/plans/{id}/publish` y `GET /api/v1/my-route`. Los endpoints de planes, eventos y red ahora requieren sesión (`Authorization: Bearer <token>`); en `/docs` usa el botón *Authorize* con el token devuelto por `/auth/login`.

Limitaciones: los endpoints originales de `app.py` (`/route`, `/route/simulate-traffic`, `/geocode`) siguen sin autenticación. No hay límite de intentos de inicio de sesión ni recuperación de contraseña (un administrativo puede asignar una nueva). Para uso fuera de la computadora local se necesita HTTPS.
