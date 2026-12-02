# EcoRoute: configuración y pruebas

Fecha: 2026-11-19

## Resumen

El proyecto tiene **25 pruebas automáticas y las 25 pasan**. La ejecución tarda unos 15 segundos.

| Grupo | Archivo | Pruebas | Qué cubre |
| --- | --- | --- | --- |
| Sistema original | `tests/test_geocoding.py` | 2 | Búsqueda de direcciones con Nominatim |
| Sistema original | `tests/test_schemas.py` | 2 | Datos de entrada de `/route` |
| Motor de rutas | `extension/tests/test_collection.py` | 5 | Dijkstra, capacidad, recálculo y API, con una red de juguete |
| Red real | `extension/tests/test_real_network.py` | 2 | Rutas sobre el mapa real de Cuauhtémoc |
| Usuarios y catálogos | `extension/tests/test_roles.py` | 8 | Roles, puntos, camiones y envío de rutas a conductores |
| Escenarios para sínodo | `extension/tests/test_escenarios_congestion.py` | 6 | Congestión en 3/4 y 1/2 del trayecto, conductor que ignora la alerta, congestión inevitable |

Ninguna prueba necesita internet. Todas usan bases de datos temporales, así que no tocan los usuarios ni el historial reales.

## El archivo .env

Se creó `.env` copiando `.env.example`. El sistema **no necesita ninguna clave** para funcionar. Las tres variables son opcionales, solo sirven para buscar direcciones y están comentadas.

| Variable | Para qué sirve | Valor por defecto |
| --- | --- | --- |
| `NOMINATIM_URL` | Servidor de búsqueda de direcciones | `https://nominatim.openstreetmap.org` |
| `NOMINATIM_USER_AGENT` | Nombre con el que la app se identifica ante Nominatim | `EcoRoute/0.2 (prototipo academico de rutas de recoleccion)` |
| `NOMINATIM_EMAIL` | Correo de contacto que se envía a Nominatim | Vacío |

`NOMINATIM_EMAIL` se dejó vacío a propósito, porque ese dato se envía al servidor público de OpenStreetMap. El `.env` está en `.gitignore`, así que no se sube a git.

**Importante: el sistema no lee el `.env` por sí solo.** El código usa `os.getenv` pero nunca llama a `load_dotenv()`. Si descomentas algún valor, arranca el servidor indicando el archivo:

```powershell
python -m uvicorn app_complete:app --env-file .env
```

Mientras todo siga comentado, esto no cambia nada.

## Cómo correr las pruebas

El entorno virtual del proyecto es `venv\` (Python 3.14). Le faltaban `pytest` y `httpx`, así que primero se instalaron. Desde PowerShell, en la carpeta del proyecto:

1. Activar el entorno:
   ```powershell
   .\venv\Scripts\Activate.ps1
   ```
2. Instalar las herramientas de prueba (solo la primera vez):
   ```powershell
   python -m pip install -r extension/requirements-test.txt
   ```
3. Correr todas las pruebas:
   ```powershell
   python -m pytest tests extension/tests -v
   ```

El resultado esperado es `25 passed`. Con `-v` se ve el nombre de cada prueba; sin él, solo el total.

## En qué se basan las pruebas

Las pruebas usan tres tipos de datos:

- un **servidor de Nominatim falso**, que no se conecta a internet;
- una **red de juguete de 4 nodos** hecha a mano;
- el **mapa real de Cuauhtémoc**, guardado en `extension/data/cuauhtemoc.graphml`.

### Sistema original (4 pruebas)

| Prueba | Qué comprueba |
| --- | --- |
| `test_geocode_parses_and_caches` | Lee bien la respuesta de Nominatim, descarta resultados sin coordenadas, guarda en caché (la segunda búsqueda no repite la petición), limita a México y envía el User-Agent propio |
| `test_endpoint_ok_and_errors` | `/geocode` responde bien, devuelve 422 si el texto es muy corto y 503 si Nominatim limita o no hay red |
| `test_route_request_accepts_coordinates` | `/route` acepta origen, destino y tipo de peso |
| `test_traffic_factor_bounds` | La simulación de tráfico acepta el punto y el factor de congestión |

### Motor de rutas, con la red de juguete (5 pruebas)

| Prueba | Qué comprueba |
| --- | --- |
| `test_parallel_edges_and_traffic` | Entre dos calles paralelas, Dijkstra elige la de menor tiempo; la congestión alarga el tiempo sin modificar el grafo original |
| `test_all_stops_once_return_and_capacity` | Cada parada se visita una sola vez, ningún camión pasa su capacidad, todos regresan al depósito y se suman los tiempos de servicio |
| `test_disconnected_and_capacity_errors` | Hay error si la capacidad no alcanza o si una parada no tiene camino |
| `test_dynamic_keeps_current_leg` | Al recalcular durante el recorrido, el tramo que el camión ya va haciendo se conserva |
| `test_api_persistence_validation_and_original` | La API pide sesión (401), guarda y recupera planes, aplica eventos y rechaza IDs repetidos o coordenadas fuera del área (422) |

### Red real de Cuauhtémoc (2 pruebas)

| Prueba | Qué comprueba |
| --- | --- |
| `test_real_study_network` | Con 6 paradas y 3 camiones, con y sin congestión, se atienden todas y cada camión vuelve al depósito |
| `test_live_traffic_on_next_leg` | Congestión encadenada a mitad del siguiente tramo, como en el dashboard: el recálculo nunca empeora a ningún camión y mejora al afectado |

Estas dos pruebas se saltan solas si falta el archivo del mapa.

### Usuarios, roles y catálogos (8 pruebas)

| Prueba | Qué comprueba |
| --- | --- |
| `test_setup_only_once_and_login` | El primer administrativo solo se crea una vez; contraseña incorrecta, token falso y cierre de sesión se rechazan |
| `test_admin_cannot_lock_self_out` | Un administrativo no puede quitarse su propio rol ni borrarse |
| `test_catalogs_validation_and_conflicts` | Puntos y camiones: códigos duplicados (409), `DEPOT` reservado, un conductor por camión y conductores sin acceso a catálogos (403) |
| `test_plan_publish_and_driver_route` | Al enviar la ruta, cada conductor ve solo la de su camión; si se reasigna el camión, la ruta pasa al nuevo conductor |
| `test_plan_from_catalog` | El plan exige depósito, puntos y camiones; deja fuera puntos desactivados y camiones sin conductor |
| `test_driver_sees_traffic_events` | El conductor ve las congestiones y la ruta recalculada del plan enviado |
| `test_plan_from_catalog_with_chosen_trucks` | Se puede elegir qué camiones usar; se rechazan camiones sin conductor o repetidos |
| `test_without_program_comparison` | La comparación "sin programa" (seguir la ruta base con congestión) contra la ruta recalculada |

### Escenarios de congestión para el sínodo (6 pruebas)

Usan el mapa real de Cuauhtémoc, el depósito en `19.4326, -99.1332` y las 6 paradas P1 a P6. Para ver los minutos de cada escenario:

```powershell
python -m pytest extension/tests/test_escenarios_congestion.py -v -s
```

| Prueba | Caso | Qué comprueba |
| --- | --- | --- |
| `test_congestion_covers_fraction_of_route[0.75-3/4]` | 1 | Se congestionan (×3) los primeros 3/4 del recorrido de un camión, contados por distancia desde la salida del depósito. El recálculo atiende las 6 paradas, regresa al depósito y ahorra tiempo frente a seguir la ruta original |
| `test_congestion_covers_fraction_of_route[0.5-1/2]` | 2 | Lo mismo con la mitad del recorrido congestionada |
| `test_more_congestion_means_more_delay` | 1 contra 2 | Con 3/4 congestionado el retraso es mayor que con la mitad, con y sin recálculo |
| `test_driver_ignores_alert` | 3 | La ruta se envía al conductor y aparece una congestión en su siguiente tramo. El conductor ve la alerta y la ruta nueva, decide seguir su ruta anterior y se mide el tiempo que pierde |
| `test_dashboard_scenario_buttons` | Dashboard | Los cuatro botones del dashboard (`POST /api/v1/scenarios`), la alerta al conductor y su decisión de seguir su ruta anterior, que el administrativo puede consultar |
| `test_unavoidable_congestion_at_stop` | 4 | La congestión rodea la parada P2, así que ninguna ruta puede esquivarla. El sistema sigue atendiendo P2, no empeora a ningún camión y reporta el retraso real sin ocultarlo |

Resultados de la última ejecución, en minutos:

| Caso | Sin congestión | Ruta original con congestión | Ruta de EcoRoute | Diferencia |
| --- | --- | --- | --- | --- |
| 1. 3/4 congestionado (solo manejo) | 20.4 | 48.9 | 41.0 | EcoRoute ahorra 8.0 |
| 2. 1/2 congestionado (solo manejo) | 20.4 | 39.9 | 32.9 | EcoRoute ahorra 6.9 |
| 3. Conductor ignora la alerta (con servicio) | 32.4 | 36.2 (ignora) | 33.0 (obedece) | Ignorar cuesta 3.2 |
| 4. Congestión inevitable en P2 (con servicio) | 12.3 | 16.3 | 16.2 | Retraso inevitable de 3.9 |

Cómo se modela cada caso:

- **Casos 1 y 2.** La congestión es un corredor de zonas de 120 m encadenadas a lo largo de la ruta. Se reporta al salir del depósito, así que el sistema puede recalcular todo el recorrido.
- **Caso 3.** El sistema no registra qué hace el conductor. "Ignorar la alerta" se mide con la ruta original recorrida con la congestión, que es lo mismo que el sistema muestra como "sin programa".
- **Caso 4.** Muestra los límites del sistema: cuando no hay forma de evitar la congestión, el recálculo apenas ayuda (0.1 min), pero no deja paradas sin atender ni promete ahorros que no existen.

## Grabar los escenarios en el dashboard

1. Arranca el servidor: `python -m uvicorn app_complete:app` y abre `http://127.0.0.1:8000/dashboard/`.
2. Ten en el catálogo el depósito, los puntos (botón «Cargar ejemplo» en Puntos de recolección) y al menos un camión con conductor.
3. En **Planificación** solo se ve el mapa. Abre **☰ Controles** (abajo a la izquierda), pulsa **Generar rutas** y después **Enviar escenario mostrado a conductores**. El panel se cierra solo al generar rutas o aplicar un escenario; para enviar las rutas, vuelve a abrirlo.
4. En **☰ Controles**, tarjeta **Escenarios de prueba**, pulsa el caso que quieras grabar. Puedes elegir la unidad afectada o dejarlo en «Automática». El panel se cierra y los camiones arrancan solos por su ruta original.
5. Con los camiones ya en camino, el cambio de ruta ocurre en el mapa:
   - aparece la congestión («Congestión detectada»);
   - EcoRoutes traza en vivo la ruta nueva y la anterior queda punteada («EcoRoutes recalculó la ruta»);
   - los camiones siguen por la ruta nueva, y el camión naranja recorre la ruta anterior sin recalcular.

   Para video va bien a 120×. El tráfico aleatorio se muestra con la misma secuencia.
6. Para grabar otro caso desde cero, vuelve a pulsar **Generar rutas** y **Enviar escenario mostrado a conductores**.

**Caso 3, con las dos pantallas:**

- Abre una ventana de incógnito e inicia sesión como el conductor de la unidad afectada (aparece en el título de la tarjeta de resultados).
- Usa incógnito porque las dos sesiones en el mismo navegador comparten el inicio de sesión.
- El conductor solo ve el mapa de su ruta, que se actualiza solo cada 3 segundos. Cuando EcoRoutes le cambia la ruta, la nueva se traza en su mapa y la anterior queda punteada. Cuando aparece el aviso **⚠ Congestión en tu ruta**, el conductor elige «Seguir mi ruta anterior» o «Seguir ruta de EcoRoute».
- Cinco segundos después de decidir, el aviso desaparece y queda solo el mapa con la ruta elegida.
- La pantalla del administrativo muestra la decisión y cuánto tiempo pierde o ahorra el conductor.

Como los escenarios se aplican con los camiones ya en camino, los casos 1 y 2 congestionan 3/4 y la mitad del trayecto que les falta, contado desde su siguiente parada. El tramo en curso se conserva.

## Observaciones

- **El `.bat` busca otro entorno.** `INICIAR_ECOROUTE_COMPLETO.bat` busca `.venv`, pero el entorno se llama `venv`. Como no lo encuentra, usa el Python global, que podría no tener las dependencias instaladas.
- **Aviso de `httpx`.** Al correr las pruebas sale un aviso de que el uso de `httpx` en el cliente de pruebas está obsoleto. Es solo un aviso, no hace fallar nada.
- **Versión de Python.** El README recomienda 3.11 o 3.12; con 3.14 todo funcionó bien.
- **Lo que no cubren las pruebas.** No se prueban las rutas originales `/route` y `/route/simulate-traffic` con un mapa descargado, ni el dashboard en el navegador más allá de comprobar que la página carga.
