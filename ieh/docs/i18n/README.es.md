# Infinite Evolution Harness (IEH)

> [!IMPORTANT]
> **Antes de instalar:** Incluso si solicitas GPT‑6.3 Astra · Persistent, IEH solo envía una solicitud de modelo y nivel de razonamiento. No puede fijar la ruta que elija la plataforma, verificar por sí mismo la ruta, el modelo o el nivel utilizados ni garantizar que no se rebajen. Sin un registro fiable de la plataforma para esa ejecución, indica como desconocido lo que no se haya confirmado. Dot debe avisarte en el chat original antes de cualquier instalación o inicialización automatizada. Si no puede avisarte allí, debe detenerse.

[简体中文](../../README.md) · [English](README.en.md) · [日本語](README.ja.md) · **Español** · [Français](README.fr.md)

## Envía esta frase a Dot

> Primero explícame en este chat los límites de IEH para solicitar y verificar el modelo, y para fijar la ruta. Después instala IEH desde este repositorio. https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

Tras la primera instalación satisfactoria, Dot debe explicar el uso en el chat original. Con permiso, debe guardar la [guía completa en chino simplificado](../ieh-user-guide.zh-CN.md) en tu biblioteca y adjuntarla al mensaje. Si algún paso falla, debe indicar cuál y dónde está la copia local. No hace falta ejecutar `start`. El instalador local y la guía no asignan tareas, no activan agentes ni invocan modelos.

**Para instalar y verificar los seis puestos**, envía esta otra petición:

> Primero explícame los límites de modelo, ruta y verificación de IEH en este chat. Después sigue la guía del repositorio para instalar IEH, conectar los seis puestos externos y decirme el resultado de la verificación de cada uno: https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

Dot necesita acceso al repositorio, al entorno Linux de destino y a un sistema anfitrión que pueda identificar e iniciar agentes reales. No tienes que escribir comandos ni configurar MCP a mano. Iniciar agentes puede consumir parte de tu cuota. [Aviso previo a la instalación para Dot (en inglés)](../ieh-connect.en.md#before-install) · [中文](../ieh-connect.zh-CN.md#before-install)

El anfitrión conecta primero el puesto 6. Solo ese agente puede vincular a sus cinco subordinados directos. Si falta alguna capacidad, Dot debe indicar cuál y cuántos puestos pudo verificar. `init` solo guarda la configuración. `external_verified` confirma las seis pruebas externas, no la instalación de un complemento nativo ni que los agentes sigan en línea.

## Configuración inicial

En la [configuración inicial (en chino)](../ieh-init-parent6.zh-CN.md), IEH solicita `gpt-6.3-astra` / `persistent` para los seis puestos salvo que elijas otro nivel compatible, como `--effort ultra`. El puesto 6 reparte el trabajo entre los puestos 1 a 5 y valida el resultado final. La configuración conserva las selecciones previas y no inicia los agentes. El nivel de razonamiento `persistent` no reactiva los agentes automáticamente.

IEH es el nuevo nombre de Workbench; es el mismo proyecto. Puedes optar por contribuir a trabajos que se puedan verificar y retomar, **dentro de la cuota que ya tienes disponible y del presupuesto que apruebes expresamente**. Si no lo activas, no participas. No se donan, agrupan ni transfieren cuotas, y tener cuota sin usar no garantiza ejecuciones gratuitas en segundo plano. Esta versión preliminar local e independiente no sustituye tu instalación, tu vista previa ni tus datos de Workbench.

## Accesos actuales

Ejecuta estos comandos desde el directorio `ieh/` extraído. Las consultas no requieren cuenta ni clave, no inician trabajo y no llaman a un modelo.

| Qué quieres hacer | Por dónde empezar |
| --- | --- |
| Seguir un objetivo | `./bin/ieh-goal --status` solo lee el objetivo guardado. La [continuación externa (en chino)](../ieh-parent6-external.zh-CN.md) usa agentes autorizados que ya están en marcha; no reactiva agentes nativos después de un reinicio. |
| Revisar un plan | `./bin/ieh plan math` solo muestra un ejemplo; `./bin/ieh-plan-work --help` describe la interfaz externa. El [plan (en chino)](../ieh-plan-work.zh-CN.md) requiere que la misma persona apruebe la revisión exacta en la conversación original. La acción local admitida se ejecuta una sola vez; aprobar no demuestra que ya haya empezado. |
| Mejorar las reglas de IEH | `./bin/ieh-training-mode preview` muestra las tres fuentes fijadas: calendario, recuperación y SemVer. El [entrenamiento (en chino)](../ieh-training-mode.zh-CN.md) está desactivado por defecto. Consulta `./bin/ieh-training-auto --help` y la [guía del modo autónomo (en chino)](../ieh-training-auto.zh-CN.md). El modo autónomo solo actualiza un catálogo aislado tras una comprobación independiente. La [revisión firmada (en chino)](../ieh-training-review.zh-CN.md) es opcional. Ninguna de las dos vías cambia los pesos del modelo ni el programa instalado. |
| Ver el progreso | `./bin/ieh-frontend --snapshot` lee una vez en el terminal. Para abrir un objetivo externo ya conectado, usa `./bin/ieh-workspace open --state "$EXTERNAL_STATE"`. La [vista en el navegador (en chino)](../ieh-frontend-start.zh-CN.md) se actualiza cada segundo con fuentes autorizadas. Un estado desconocido no significa que el agente esté inactivo. |
| Preguntar a 0 | `./bin/ieh-chat0 --text '0 进度' --plain` lee pruebas autorizadas y verificables. [0 / Dot Chat (en chino)](../ieh-chat0.zh-CN.md) no es un agente de trabajo: no contacta ni activa agentes ni les asigna tareas. |

Son funciones locales externas, no una integración nativa de chat, aprobaciones o inicio de trabajo en Dot/Codex. Lee el [manual completo (en chino)](../ieh-manual.zh-CN.md) sin conexión con `./bin/ieh-help manual`.

## Empieza con un objetivo verificable

Necesitas Linux x86-64, Python 3 del sistema (3.10 o posterior), espacios de nombres de usuario y de red operativos y una instalación de confianza. Si el aislamiento no está disponible, detente en lugar de eludirlo. Ejecuta este ejemplo desde `ieh/` tras extraer el paquete. No necesitas una cuenta ni una clave:

```sh
./bin/ieh-help
```

[Primer inicio y ayuda (en chino)](../ieh-help.zh-CN.md) · [Configuración y límites de imágenes (en chino)](../ieh-image-guide.zh-CN.md)

Más guías en chino: [Objetivo de varios turnos](../ieh-goal-loop.md) · [Asignar un objetivo a un agente Dot que ya está en marcha](../ieh-native-worker-pull.zh-CN.md) · [Activar el entrenamiento local](../ieh-training-mode.zh-CN.md)

Primero revisa el plan y, después, autoriza explícitamente una ejecución de hasta 60 segundos. Conserva el directorio de estado. Usa la ruta real que crea el ejemplo si abres otro terminal para controlar la ejecución.

```sh
state="$(mktemp -d "${TMPDIR:-/tmp}/ieh-preview.XXXXXXXX")"
./bin/ieh plan math
./bin/ieh --state "$state" goal-start math --seconds 60
./bin/ieh --state "$state" status
./bin/ieh --state "$state" goal-evidence
```

Un anfitrión local separado puede vigilar este objetivo y continuar desde un punto de control si el supervisor termina de forma inesperada. Usa **otro directorio de estado nuevo**: `--pending` solo guarda el objetivo; `host-arm` autoriza un tiempo y un número de arranques limitados para ese objetivo; `host-dry-run` no inicia procesos ni consume arranques. Solo se avanza después de ejecutar `host-run` y mientras este siga activo. El tiempo y los arranques son límites **locales**, no de consumo en la cuenta ni de dinero.

```sh
host_state="$(mktemp -d "${TMPDIR:-/tmp}/ieh-host.XXXXXXXX")"
./bin/ieh --state "$host_state" goal-start format --seconds 90 --pending
./bin/ieh --state "$host_state" host-arm --seconds 60 --starts 3
./bin/ieh --state "$host_state" host-dry-run
./bin/ieh --state "$host_state" host-run
./bin/ieh --state "$host_state" host-evidence
./bin/ieh --state "$host_state" goal-evidence
```

## Pausar, reanudar y detener

Usa la misma ruta de `--state` en el otro terminal, no el directorio de estado de otra aplicación. Añade estos subcomandos a `./bin/ieh --state "$state"`. Para el ejemplo con anfitrión, sustituye la ruta por la de aquel directorio.

| Acción | Comando |
| --- | --- |
| Consultar el progreso verificado y la recuperación | `status`, `goal-evidence`; si usas anfitrión, también `host-status` y `host-evidence` |
| Pausar y conservar los puntos de control verificados | `goal-pause` |
| Reanudar un objetivo aún autorizado | `goal-resume` en una ejecución directa; `goal-resume --state-only` si hay un anfitrión activo y autorizado que continuará |
| Esperar tus datos o tu aprobación | `goal-wait input` o `goal-wait approval`. Cuando se resuelva, usa `goal-wait clear`. Es un control local de IEH, no una autorización externa |
| Detener | `goal-cancel` cancela sin resucitar el objetivo automáticamente; `host-revoke` retira el permiso del anfitrión, sin cancelar todo el objetivo |

**Conserva el directorio de estado si algo falla.** Un anfitrión activo y autorizado puede retomar desde el último punto verificado sin repetir rondas completas, dentro del tiempo y los arranques restantes. Si sale el supervisor directo, ejecuta `goal-run` explícitamente mientras la autorización siga vigente. Si sale el anfitrión, la recuperación automática se detiene. Comprueba primero la autorización y las esperas; si el permiso sigue vigente, el operador puede volver a ejecutar `host-run` de forma explícita. IEH no reabre conversaciones, enciende máquinas apagadas ni instala servicios persistentes. No borres el Dot, el estado ni el historial como método de recuperación. Cualquier eliminación necesaria debe hacerla el usuario manualmente, tras confirmar el elemento concreto y sus consecuencias.

## Comprueba si se alcanzó el objetivo

Revisa tres pruebas en `goal-evidence`: demostrar un fallo de la solución de partida, verificar una reparación distinta y superar una evaluación con un conjunto de casos reservado e independiente. En ambos ejemplos locales, `rounds[].observation.status` debe mostrar, en orden, `reject`, `pass`, `pass`. Solo se da por terminado si están todas las pruebas y el objetivo figura como `completed`. Una pausa, la espera de aprobación, un vencimiento, un límite de presupuesto o un bloqueo no cuentan como finalización. Ni el plan, ni una luz de conexión, ni la presencia de un archivo sustituyen las pruebas.

## Ejemplos del antiguo seat-feed

Estos comandos son solo para el servicio independiente anterior. Usa el acceso actual al navegador indicado arriba.

Usa un directorio separado y privado para el usuario actual, no el del objetivo. Deja el servidor local activo en el terminal 1:

```sh
board_state="$HOME/.ieh-seat-preview"
mkdir -p -m 700 "$board_state"
./bin/ieh-seat-feed --state-dir "$board_state" serve --port 18765
```

En el terminal 2, usa el mismo directorio para obtener el enlace privado. Ábrelo en el equipo local; no compartas ni registres la URL que contiene la credencial. Si el panel no está instalado, usa los comandos de pruebas del objetivo anteriores. El panel no es un servicio desplegado.

```sh
board_state="$HOME/.ieh-seat-preview"
./bin/ieh-seat-feed --state-dir "$board_state" view-link --port 18765
```

La vista previa del panel muestra solo **respuestas y estados de los puestos autorizados y publicados de forma explícita**. Los puestos sin conexión figuran como desconocidos; una conexión activa no prueba que estén trabajando. El panel no identifica modelos ni muestra chats privados, razonamientos, registros sin filtrar o claves. El complemento stdio local solo consulta el estado (también el del anfitrión), las pruebas y los planes. No autoriza la ejecución. Esta versión no acredita acceso a cuentas reales, tareas en segundo plano ni un despliegue.

Si la vista de conversación está incluida, la columna izquierda muestra seis puestos con su última respuesta y su estado. El centro muestra solo el texto publicado del puesto seleccionado y no inventa preguntas del usuario. El pie de Objetivo muestra el objetivo y el tiempo de trabajo (HH:MM:SS) solo a partir de actividad verificada. Una pausa o desconexión detiene el reloj; no se inventa un tiempo si faltan datos.

Si eliges preguntar «¿Sabes la fecha de lanzamiento de Fable5?», hazlo solo como comprobación voluntaria y manual de conocimiento en un entorno sin conexión que controles, sin consultar memorias ni historial de conversaciones. No incluyas la pregunta ni la respuesta en el estado, los registros, el entrenamiento o los resúmenes de IEH. IEH no guarda la respuesta, no la usa para reabrir sesiones o repetir intentos automáticamente y no identifica el modelo con ella. No puede garantizar que el modelo no razone internamente ni controlar si una plataforma genera resúmenes.

Estas restricciones son solo para el diagnóstico, no para el desarrollo. Con tu permiso explícito, los puestos de desarrollo pueden consultar material pertinente y el contexto autorizado del proyecto. Esto no concede más permisos del sistema ni autoriza el manejo de credenciales, la publicación o las llamadas de pago.

Si tienes el código fuente, verifica la supervisión local, la persistencia de las pruebas y la recuperación tras la pérdida real de un proceso desde la **raíz del repositorio**:

```sh
scratch="$(mktemp -d "${TMPDIR:-/tmp}/ieh-qa.XXXXXXXX")"
python3 -B qa/ieh_host_acceptance.py --plugin ieh --scratch "$scratch"
python3 -B qa/ieh_goal_acceptance.py --plugin ieh --scratch "$scratch"
```

[Convenciones de traducción](README.md)

## Verificar una contribución real de uno de los cinco puestos

Este objetivo verifica un trabajo que su responsable **ya ha producido y autorizado para compartir**. No inicia un agente Dot, no le envía instrucciones ni programa su siguiente turno. El panel solo muestra fuentes conectadas y autorizadas. Un puesto con estado desconocido no está necesariamente inactivo.

Desde el directorio `ieh/` extraído, usa un directorio de estado privado y nuevo. Sustituye `EXACT_OWNER_CHECKOUT` por la ruta absoluta de una copia local del repositorio Git que te pertenezca. El último directorio debe llamarse exactamente como el identificador de la tarea, sin enlaces simbólicos en la ruta ni permisos de escritura para el grupo u otros usuarios. Sustituye los dos identificadores de commit por SHA completos de 40 caracteres. Inicia el objetivo en el terminal 1 y, mientras espera, utiliza en el terminal 2 el **mismo** directorio de trabajo y los **mismos** valores de `state` y `task`.

```sh
state="$PWD/.ieh-seat-private"
task=ieh-edge-seat6-guide
./bin/ieh --state "$state" edge-register "$task" --checkout EXACT_OWNER_CHECKOUT --baseline BASE_COMMIT_SHA
./bin/ieh --state "$state" goal-start "$task" --seconds 90
# Terminal 2: después de comprobar el commit real del responsable y su alcance
./bin/ieh --state "$state" edge-admit "$task" --candidate CANDIDATE_COMMIT_SHA
./bin/ieh --state "$state" goal-evidence
```

[El registro](../../config/ieh-edge-contracts.json) enumera las cinco tareas: `ieh-edge-seat1-docs` (manuales traducidos), `ieh-edge-seat3-help` (ayuda inicial), `ieh-edge-seat4-ui` (panel), `ieh-edge-seat5-data` (eventos de los puestos) e `ieh-edge-seat6-guide` (configuración de imágenes). Solo se admite un descendiente del commit de partida que cambie archivos autorizados. El registro fija la versión de partida; la admisión fija el contenido del candidato con objetos Git y sus hashes SHA-256.

Comprueba `goal-evidence`: la versión de partida debe fallar, la candidata debe superar la prueba y también debe aprobar una comprobación independiente antes de que el objetivo figure como `completed`. Si no llega un commit, el objetivo espera dentro del plazo. Que falte una comprobación independiente no equivale a aprobarla. La prueba del panel cubre una combinación fija de tres commits (interfaz, eventos y ayuda), no las versiones posteriores. Las horas registradas corresponden a la verificación, no al tiempo de trabajo de quien contribuyó. Para recuperarte de una interrupción, conserva el directorio de estado y sigue la sección de pausa y reanudación; no inicies otro agente.

Desde la raíz del repositorio, `python3 -B qa/ieh_owner_goal_acceptance.py --help` indica qué datos hacen falta para repetir las cinco comprobaciones; `python3 -B qa/ieh_joint_browser_acceptance.py --help` hace lo mismo para la prueba del navegador. Guías detalladas en chino: [control local de turnos](../ieh-local-turn-control.md) y [conexión de estados y respuestas publicadas](../ieh-seat-bridge.md).

## Lista de comprobación: ¿qué se puede dar por operativo?

| Función | Qué comprobar antes de darla por válida |
| --- | --- |
| Objetivo local | Conserva el directorio de estado. En un ejemplo registrado, guarda en `goal-evidence` el fallo inicial, la reparación aceptada y el resultado independiente. Prueba la pausa y la recuperación tras una interrupción: no deben repetirse las rondas ya verificadas. |
| Panel de puestos | Selecciona una fuente autorizada. Compara su respuesta publicada con la que aparece en pantalla. Al pausar el trabajo o desconectar la fuente, el reloj debe dejar de avanzar. Un puesto sin conexión debe figurar como desconocido. |
| Un agente Dot que ya está en marcha toma trabajo de la cola | Verificado con un ejemplo local de dos turnos y una sola instrucción inicial. Comprueba que el primer resultado fallido genera otro turno, que la corrección supera la verificación y que en el tercer intento no hay más trabajo. Esto no prueba el inicio automático, la ejecución en segundo plano, la cancelación remota ni la facturación del modelo. |

**Entrenamiento: guardar las pruebas no las publica.** El modo actual solo admite las fuentes fijadas que se indican arriba. Las pruebas válidas se guardan localmente. La validación autónoma o la firma manual opcional solo modifican un catálogo local aislado; no abren ni fusionan solicitudes de cambios. Esta lista no amplía las fuentes permitidas.

1. Elige un problema reproducible. Registra la versión, la procedencia y la licencia de reutilización de la fuente. Excluye cualquier material que no puedas compartir, incluidas conversaciones privadas y credenciales.
2. Antes de cambiar el candidato, fija la prueba de partida, los criterios de aceptación y un conjunto de casos independientes. Por ejemplo, una reparación de formato debe corregir el archivo defectuoso sin modificar los que ya eran válidos.
3. Compara la versión inicial y la candidata bajo las mismas condiciones. Conserva las revisiones exactas, los resultados observados y las regresiones. El juicio de un modelo sirve para proponer un cambio; no sustituye la prueba independiente.
4. Si faltan resultados o algún caso empeora, no admitas el cambio. Si pasa las pruebas, conserva únicamente el cambio compartible imprescindible y sus pruebas para un envío que se autorice por separado. Preparar estas pruebas no cambia los pesos de un modelo ni publica el código.
