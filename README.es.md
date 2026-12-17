<div align="center">

<a href="https://aralem.dev/arslan/">
  <img src="docs/assets/readme/banner.jpg" alt="Arslan — hace el trabajo y pregunta antes de actuar. La Arslan Island en el notch del Mac espera tu aprobación para mover archivos." width="100%">
</a>

<br/><br/>

**Un agente de IA de código abierto que vive en tu Mac — y obedece a tu iPhone.**<br/>
**Usa tu terminal y tus apps, y sigue trabajando mientras hablas.**<br/>
**Todo lo que actúa en tu nombre espera *tu* clic.**

<br/>

[![Release](https://img.shields.io/github/v/release/mirzatghayrat/arslan?style=flat-square&color=34d399&label=release)](https://github.com/mirzatghayrat/arslan/releases/latest)
[![License](https://img.shields.io/badge/license-Apache--2.0-4c72e0?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/macOS_11+-Apple_Silicon-111?style=flat-square)](README.md#status--honest-about-whats-proven)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-2ea44f?style=flat-square)](CONTRIBUTING.md)

<br/>

<a href="https://github.com/mirzatghayrat/arslan/releases/latest/download/Arslan-macos-arm64.dmg"><img src="docs/assets/btn/es-download.png" alt="Descargar para macOS" height="28"></a>&nbsp;&nbsp;<a href="https://aralem.dev/arslan/"><img src="docs/assets/btn/es-website.png" alt="Sitio web" height="28"></a>&nbsp;&nbsp;<a href="docs/QUICKSTART.md"><img src="docs/assets/btn/es-quickstart.png" alt="Inicio rápido" height="28"></a>&nbsp;&nbsp;<a href="SECURITY.md"><img src="docs/assets/btn/es-security.png" alt="Seguridad" height="28"></a>&nbsp;&nbsp;<a href="CONTRIBUTING.md"><img src="docs/assets/btn/es-contributing.png" alt="Contribuir" height="28"></a>

<a href="README.md"><a href="https://aralem.dev/arslan/docs/"><b>📖 Documentación técnica</b></a> <sub>(inglés · chino)</sub>

<img src="docs/assets/btn/lang-en.png" alt="English" height="22"></a>&nbsp;<a href="README.zh-CN.md"><img src="docs/assets/btn/lang-zh.png" alt="简体中文" height="22"></a>&nbsp;<a href="README.de.md"><img src="docs/assets/btn/lang-de.png" alt="Deutsch" height="22"></a>&nbsp;<a href="README.ja.md"><img src="docs/assets/btn/lang-ja.png" alt="日本語" height="22"></a>&nbsp;<img src="docs/assets/btn/lang-es-on.png" alt="Español" height="22">&nbsp;<a href="README.tr.md"><img src="docs/assets/btn/lang-tr.png" alt="Türkçe" height="22"></a>

</div>

---

<div align="center">
  <img src="docs/assets/readme/island.gif" alt="Arslan — hace el trabajo y pregunta antes de actuar. La Arslan Island en el notch del Mac espera tu aprobación para mover archivos." width="760">
  <br/>
  <sub>Un trabajo en segundo plano, en directo en el notch: trabaja, <b>se detiene a preguntar</b> antes de mover tus archivos y luego te cuenta lo que encontró.</sub>
</div>

## Pídele cosas como

> *“Reúne las facturas de este año de Descargas en una carpeta y dime qué meses faltan.”*<br/>
> *“¿Cuántos archivos duplicados hay en Descargas? Mueve las copias a la Papelera y conserva el más reciente.”*<br/>
> *“Convierte sales_q3.csv en un informe de una página con un gráfico.”*<br/>
> *“Crea una nota en Notas con los tres puntos de esta reunión.”*<br/>
> *“Cada mañana a las 9, mira esta página y avísame si cambió el precio.”*

Sigues hablando mientras trabaja. Todo lo que envía, publica, instala una capacidad o toca otra app **te pregunta primero** — en tu Mac o en tu iPhone. Un borrado fuera de la carpeta de trabajo no se ejecuta en absoluto: Arslan nombra las rutas para que las borres tú mismo.

## Empieza en un minuto

1. **[Descarga Arslan para macOS](https://github.com/mirzatghayrat/arslan/releases/latest/download/Arslan-macos-arm64.dmg)** (Apple Silicon, macOS 11+) — firmado, notarizado y se actualiza solo.
2. Arrástralo a **Aplicaciones** y ábrelo.
3. Pega una clave de API de modelo en Ajustes — OpenAI, Anthropic, Gemini, DeepSeek, Qwen, Kimi, OpenRouter y más — o conecta un modelo local con **Ollama**.

Y ya está. Sin cuenta, sin registro, sin servidor de Arslan.

## Novedades de 0.1.66 — el sandbox es el límite, los valores por defecto de Claude Code, resultados de herramientas e imágenes conservados entre turnos

0.1.66 cambia la forma en que Arslan pregunta. Dentro del sandbox, donde el propio macOS contiene lo que puede hacer un comando, Arslan sigue los valores por defecto de Claude Code y pregunta menos: un comando largo sigue ejecutándose en segundo plano en vez de detenerse, un comando puede ejecutar un servidor de desarrollo, una escritura de archivo en tu carpeta de trabajo no pide tarjeta cuando deshacer la cubre, y «Acceso total» solo pregunta por lo que su sí no puede contener. Salir del sandbox se pide para cada comando, con una tarjeta que empieza por lo que hace el comando. Las herramientas se llaman como las llama Claude Code, lo que devolvieron y las imágenes que pegas se conservan para los turnos siguientes, y deshacer devuelve por defecto solo lo que el turno escribió con certeza. Un borrado fuera de la carpeta de trabajo no se ejecuta: el paso nombra cada ruta para que la borres tú mismo. Las tarjetas se sitúan en la conversación, en el paso que preguntó, y una tarjeta solo se aprueba donde se muestra entera. Las correcciones de seguridad mantienen los secretos del servidor, la Papelera, la carpeta temporal de cada ejecución y la caché de descargas de cada carpeta de trabajo fuera del alcance de otros comandos, y la clave SSH de Arslan nunca se escribe en disco. Tus recuerdos viven ahora en un único almacén. Entre los huecos que siguen abiertos: un proceso que un comando deja en marcha puede actuar después de las comprobaciones del comando, y un comando en el sandbox puede llegar a cualquier puerto en el que escuche un programa local. [Notas completas →](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.66)

Recientemente:
- **[0.1.65](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.65)** — un hotfix sobre 0.1.64: una opción más con la que un programa ejecuta otro programa se lee como un comando, un comando de la lista de nunca (**forbid**) detrás de más formas de lanzador se rechaza, una petición de añadir un servidor MCP, una skill o un plugin se dirige a la tarjeta de instalación, y una tarea programada que se dispara en una conversación ocupada espera al siguiente tic.
- **[0.1.64](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.64)** — pregunta solo cuando importa: «Preguntar solo si hay riesgo» vuelve a ser el valor por defecto; cada conversación tiene su propio modo (Planificar, Preguntar en cada paso, Preguntar solo si hay riesgo, Acceso total); los comandos de terminal, Python y los servidores MCP que instala Arslan se ejecutan en un sandbox que lo deniega todo por defecto y cuya única red es el proxy del propio Arslan; las tareas programadas vuelven a ejecutar comandos, dentro del sandbox; llegan los chats laterales, las subsesiones, las preguntas rápidas desde el iPhone y una página «Programadas»; el Inbox y el resumen matutino se han eliminado; el modo objetivo viene incluido, desactivado por defecto.

<div align="center">
  <img src="docs/assets/readme/devices.jpg" alt="Arslan en un Mac — un trabajo en segundo plano reúne facturas — y Arslan para iPhone con una aprobación pendiente" width="100%">
</div>

<p align="center"><sub>Mac: de la película de lanzamiento de 0.1.52, interfaz reconstruida desde el código, escena preparada. iPhone: una grabación de pantalla real. <a href="https://aralem.dev/arslan/#film">▶ Todo el sistema en 60 segundos</a></sub></p>

## Por qué Arslan

| | |
|---|---|
| **Un bucle, cada acción tras una puerta** | Un mensaje entra en un bucle nativo de llamadas a herramientas. El modelo propone; una función de política fija — no otro modelo — responde **run**, **ask** o **forbid** antes de cada comando de shell. Los resultados vuelven envueltos como datos no confiables, así que las instrucciones escondidas en una web se leen, no se obedecen. |
| **Sigue trabajando mientras hablas** | El trabajo largo se convierte en un trabajo en segundo plano y el turno termina. Un trabajo acaba **done**, **partial**, **blocked** o **stopped** — nunca en silencio. Las tareas programadas van como mucho cada 15 minutos (hasta 10), y lo que tu Mac se perdió dormido no se repite. |
| **El estado, en el notch** | La **Arslan Island** muestra lo que está haciendo, pregunta cuando te necesita y avisa cuando termina. Barra de menús, pulsar para hablar y un botón Stop para lo que esté en marcha. |
| **Manos: se pregunta, no se supone** | Apps del Mac con Arslan Hands, el navegador propio de Arslan, tus Atajos, AppleScript. Nunca escribe en un campo de contraseña y nunca toca Acceso a Llaveros, gestores de contraseñas, Ajustes del Sistema, avisos de seguridad de macOS, el Centro de notificaciones ni a sí mismo. |
| **Tu Mac en el bolsillo** | Arslan para iPhone (pronto en la App Store) habla con tu Mac a través de **tu propio iCloud privado**, cifrado de extremo a extremo. La misma tarjeta de aprobación aparece en ambos; gana la primera respuesta. Desde 0.1.66 una tarjeta solo se aprueba donde se muestra entera: el iPhone aprueba una tarjeta de comando cuya única línea es el comando completo, y las demás tarjetas allí son solo de consulta. Una tarjeta sin respuesta espera 30 minutos, y que se agote el plazo no es un no (desde 0.1.61; las versiones anteriores la rechazaban a los 300 s). |
| **Local primero, con tu propia clave** | La memoria vive en SQLite en tu Mac; tu proveedor de modelos solo ve los turnos que envías, con tu clave. **Arslan no tiene servidores.** Corrígelo una vez y recordará la práctica — con Deshacer. |
| <img src="docs/assets/icons/shield-check.svg" width="16"> **Tus credenciales siguen siendo tuyas** | Arslan nunca obtiene ni inyecta las credenciales de tus cuentas. Las conexiones autenticadas (App Store Connect y similares) siguen desactivadas hasta que un intermediario de credenciales aislado supere la revisión de seguridad — ver [W11](docs/companion/W11-security-boundary.md). Un comando que apruebas fuera del sandbox se ejecuta con tus propios permisos. |

## Un turno, de principio a fin

<div align="center">
  <img src="docs/assets/readme/loop.jpg" alt="El bucle: Mensaje, Bucle, Política, Sandbox, Resultado — cada paso nombra el archivo que lo hace cumplir" width="100%">
</div>

| Paso | Qué pasa | Dónde se aplica |
|---|---|---|
| **Mensaje** | Desde la ventana, tu iPhone o tu voz — una conversación, un bucle | `server/orchestrator/arslan.py`, `server/services/phone_bridge.py` |
| **Bucle** | Llamadas nativas a herramientas; el plan lo guarda el host; una respuesta cortada continúa en vez de adivinar; 75 s por llamada al modelo | `server/orchestrator/tool_loop.py` |
| **Política** | `run` · `ask` · `forbid`, una función pura del texto del comando | `server/services/terminal_policy.py` (lectura de comandos y suelo inamovible adaptados de Hermes Agent, MIT) |
| **Sandbox** | Seatbelt de macOS, que desde 0.1.64 lo deniega todo por defecto: un comando solo escribe en la carpeta de trabajo, en carpetas temporales y en la caché de herramientas propia de su carpeta de trabajo; claves SSH, llavero, datos de otras apps, la Papelera y datos de Arslan quedan cerrados; solo llega a la red a través del proxy del propio Arslan; las claves del modelo y los secretos del servidor nunca llegan a un comando; un comando que sigue en marcha al llegar a su límite (2 min por defecto, 10 como máximo) pasa a segundo plano | `server/services/command_sandbox.py`, `sandbox_proxy.py`, `terminal_exec.py` |
| **Resultado** | Envuelto como no confiable y revisado antes de llegarte; un guardián determinista detecta afirmaciones de trabajo que nunca se hizo | `server/orchestrator/untrusted.py`, `promise_guard.py` |

## La puerta

<div align="center">
  <img src="docs/assets/readme/gate.jpg" alt="La puerta en el sitio del proyecto: escribe un comando y ve la respuesta real de Arslan — forbid para leer contraseñas del llavero" width="100%">
</div>

| Respuesta | Cuándo | Ejemplos (cada uno es la respuesta real de `terminal_policy.assess()`) |
|---|---|---|
| **run** | Leer, listar, convertir, compilar, descargar una página, cambiar archivos de la carpeta de trabajo | `ls -la ~/Downloads` · `ffmpeg -i talk.mov talk.mp4` · `npm run build` · `curl -s https://example.com` · `rm -rf build/` |
| **ask** | Actuar hacia fuera en tu nombre, salir de la carpeta de trabajo o tocar el sistema, o un comando que Arslan no puede leer | `git push --force` · `npm publish` · `mail -s …` · `scp … mac-mini:` · `osascript …` · `rm -rf ~/Documents/old` · `kill -9 4242` · `curl … \| sh` |
| **forbid** | Nunca, en ningún modo; no se muestra tarjeta | `security find-generic-password … -w` · `cat ~/.arslan/secret_key` · `rm -rf ~` · `sudo …` · `shutdown` |

La tabla es lo que decide por sí solo el texto del comando. Desde 0.1.64, lo que pasa después lo decide el modo de la conversación, que se elige junto al cuadro de entrada: «Planificar», «Preguntar en cada paso», «Preguntar solo si hay riesgo» (por defecto) o «Acceso total». Con «Preguntar solo si hay riesgo», un comando **run** se ejecuta dentro del sandbox sin tarjeta, y un comando **ask** muestra una tarjeta cuya respuesta vale solo para esta vez. Un comando que es **ask** solo porque Arslan no puede leerlo (`curl … | sh`) se ejecuta dentro del sandbox sin tarjeta y, desde 0.1.66, solo llega a los sitios que aprobaste. «Preguntar en cada paso» pregunta antes de cada comando nuevo; «Preguntar solo si hay riesgo» recurre a él, y dice por qué, mientras el sandbox esté apagado o no pueda arrancar, o la carpeta de trabajo sea tu carpeta de inicio. Si Arslan no puede guardar un punto de control para deshacer, los comandos se ejecutan igual y la ventana avisa una vez de que los cambios en esta carpeta no se pueden deshacer. Desde 0.1.66 un borrado fuera de la carpeta de trabajo no se ejecuta en absoluto: el paso nombra cada ruta para que la borres tú mismo. Un comando sale del sandbox solo con tu clic en su tarjeta (solo para ese comando) o con «Acceso total», que responde por sí mismo a la tarjeta de un comando sean cuales sean las reglas de solo esta vez con las que coincidió, y aun así pregunta por los pagos, `launchctl`, `open`, `at` y `batch` fuera del sandbox, crontab y los ítems de inicio, AppleScript y Atajos, una escritura en un archivo de credenciales o de ajustes, fuera del sandbox una escritura en un archivo que se ejecutará más tarde y un comando que Arslan no puede leer, y un borrado que no puede situar dentro de la carpeta de trabajo. Un comando **forbid** nunca se ejecuta. Lo que le dijiste a Arslan que recordara aparece en Ajustes › Lo que Arslan puede hacer › Respuestas recordadas, y allí puedes retirar cada respuesta. La puerta protege de errores e instrucciones coladas — no es una jaula: un comando que dejas salir del sandbox se ejecuta con tus permisos. Prueba 64 comandos en el [sitio del proyecto](https://aralem.dev/arslan/#gate).

## Manos, trabajo en segundo plano y el iPhone

<div align="center">
  <img src="docs/assets/readme/hands.jpg" alt="Manos: apps del Mac con Arslan Hands, el navegador, Atajos y AppleScript; visible y detenible; apps que nunca se tocan" width="100%">
</div>

<div align="center">
  <img src="docs/assets/readme/iphone.jpg" alt="Mac y iPhone: cifrado de extremo a extremo a través de tu iCloud privado (X25519, HKDF-SHA256, ChaCha20-Poly1305, Ed25519), gana la primera respuesta, la cara de la Island" width="100%">
</div>

El enlace con el iPhone no tiene servidor de Arslan ni relé: los mensajes viajan por una zona de CloudKit en tu base de datos privada de iCloud — acuerdo de claves X25519, HKDF-SHA256, ChaCha20-Poly1305, firmas Ed25519. Los mensajes entregados se borran; lo que quede lo borra Arslan para Mac cuando tiene más de 7 días — el Mac lo comprueba aproximadamente una vez al día mientras está encendido y en línea, y si no, más tarde.

## Privacidad

<div align="center">
  <img src="docs/assets/readme/privacy.jpg" alt="Quién ve qué: este Mac todo, tu proveedor de modelos los turnos que envías, iCloud texto cifrado y enrutamiento, los servidores de Arslan nada — porque no existen" width="100%">
</div>

## Instalación

Desde el código (colaboradores): consulta **[docs/QUICKSTART.md](docs/QUICKSTART.md)**.

Reconocimiento de texto en imágenes y PDF escaneados, la postura de seguridad completa, variables de entorno y copias de seguridad: consulta el [README en inglés](README.md#install) (la versión en inglés es la de referencia).

## Estado — honestos sobre lo comprobado

- **Pre-v1.** Por ahora solo macOS 11+ en Apple Silicon. Los sandboxes son seatbelt de macOS; en otras plataformas el Python generado se rechaza, y un comando de shell pregunta primero (salvo que la conversación esté en «Acceso total») y luego se ejecuta sin sandbox, indicándolo.
- **Tu propia clave de modelo.** Arslan funciona con tu cuenta; te factura tu proveedor. El transporte nativo de herramientas está implementado y probado a nivel de protocolo para rutas compatibles con OpenAI, Anthropic y Gemini — no es una certificación en vivo de cada modelo o endpoint.
- **Hands aún no puede hacer clic en una posición de la pantalla ni arrastrar.** Llega a una ventana de otro escritorio yendo allí un momento (mientras tomar prestado el primer plano esté activado). Una tecla pulsada en los ~50 ms en que una app salta al frente va a esa app, y una ventana grande (Notas con muchas notas) puede tardar 10–20 segundos en leerse.
- **Arslan para iPhone llega pronto a la App Store.** La parte de Mac está en 0.1.53.
- **El gasto tiene un límite por defecto, no una garantía.** Cada respuesta y cada tarea en segundo plano se detiene en 2 $ de gasto en el modelo (Ajustes › Segundo plano), contando solo los modelos con precio conocido; pon aun así un límite duro en la facturación de tu proveedor.
- **«Preguntar solo si hay riesgo» vuelve a ser el valor por defecto (0.1.64).** Un comando se ejecuta sin tarjeta salvo que una regla lo señale, dentro de un sandbox que lo deniega todo por defecto y cuya única red es el proxy del propio Arslan. Solo los servidores MCP que instala Arslan se ejecutan en ese sandbox; uno que añades a mano, o que importas de Claude Code o Codex, se ejecuta fuera. La ejecución propia de una tarea programada ejecuta, dentro del sandbox, solo los comandos que ese modo ejecutaría sin tarjeta; los demás se rechazan y aparecen bajo la tarea en la página «Programadas».
- **Algunos comandos todavía se leen como propios de otro programa (0.1.65).** Un comando de la lista de nunca (**forbid**) iniciado mediante un ejecutor de paquetes, o mediante un programa que inicia comandos y que Arslan no tiene en su lista, puede ejecutarse sin tarjeta: dentro del sandbox, y fuera de él tras tu clic en su tarjeta o con «Acceso total», y puede enviar datos. El arreglo previsto para 0.1.66 no llegará: dentro del sandbox, macOS contiene lo que puede hacer un comando así, salvo lo que envía; los detalles están en [SECURITY.md](SECURITY.md).
- **Un proceso que un comando deja en marcha puede actuar después de las comprobaciones del comando (0.1.66).** Por ejemplo, puede escribir un hook de git en un repositorio bare de la carpeta de trabajo, como ocurre con el sandbox de Claude Code. Arslan indica en el paso cuándo un comando deja un proceso en marcha; revisa los hooks y la configuración de un repositorio antes de usar git en él.
- Las API, esquemas y valores predeterminados pueden cambiar antes de v1.

## Comunidad

- ¿Un error o una idea? [Abre un issue](https://github.com/mirzatghayrat/arslan/issues).
- ¿Quieres ayudar? Empieza por [CONTRIBUTING.md](CONTRIBUTING.md).
- El sitio del proyecto está en [`docs/index.html`](docs/index.html) (GitHub Pages). Las imágenes de este README son capturas de ese sitio.

## Licencia

Apache-2.0. Consulta [LICENSE](LICENSE) y [NOTICE](NOTICE). Los avisos de terceros — incluidos Hermes Agent (MIT) y agent-desktop (Apache-2.0, compilado en Arslan Hands desde un fork que incluye un cambio de Arslan) — están en [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Iconos: [Lucide](https://lucide.dev) (ISC).

---

<div align="center">
<sub>Si Arslan te resuena, <a href="https://github.com/mirzatghayrat/arslan/stargazers">una <img src="docs/assets/icons/star.svg" width="12" height="12"> ayuda a que otros lo encuentren</a>.</sub>
</div>
