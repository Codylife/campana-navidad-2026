# Campaña de Navidad 2026 a asociaciones

Envía, uno a uno, el correo de Navidad de Codylife a asociaciones, desde
**Codylife <asociaciones@codylife.net>** (Zoho Mail, servidor de Europa). Cada correo va a una
sola dirección, con versión HTML y de texto plano. Quien no quiera recibir más correos solo tiene
que responder **BAJA**.

## Qué hay aquí

| Fichero | Qué es |
|---|---|
| `correo-general.html` / `.txt` | El correo general |
| `correo-ninos.html` / `.txt` | El correo para asociaciones de niños |
| `campana.py` | Envío, calendario, lectura del buzón y paradas automáticas |
| `pruebas.py` | Pruebas sin red, con direcciones inventadas (`python3 pruebas.py`) |
| `.github/workflows/campana.yml` | La tarea programada |

**Lo que NO está aquí en claro:** la lista de contactos, el registro de envíos, las bajas y los
rebotes. Están **cifrados** (AES-256) en la carpeta `estado/`, y sin la clave son ilegibles. En los
logs de Actions solo salen recuentos.

## Calendario

Laborables, de 9:00 a 20:00 de España, nunca más de 15 correos por hora. 30 el lunes 14/12, 60 el
martes 15, 100 el miércoles 16 y 150 al día desde el jueves 17. Se sube de escalón solo si el día
de envío anterior no tuvo rechazos ni avisos de Zoho. No envía nada si `estado/autorizado` no dice `si`.

## Paradas automáticas

Se para sola y avisa si Zoho rechaza un envío (sin reintentar), si llega al buzón un aviso de Zoho
o un correo devuelto por spam, bloqueo o reputación (al primero), o si los buzones inexistentes o
llenos de un día pasan del 10 % y son 4 o más (los devueltos que no se entienden, el 5 %). Lee la
bandeja de entrada, «Notification» y «Correo no deseado». Si el aviso no se puede mandar por Zoho, la ejecución
acaba en error y avisa GitHub. No vuelve a enviar hasta `reanudar` (Actions → Run workflow).

## Secretos que necesita (Settings → Secrets and variables → Actions)

`ZOHO_APP_PASSWORD`, `CAMPANA_CLAVE` y `CAMPANA_AVISOS_A`.

## Parar a mano

Actions → «Campaña Navidad 2026» → «…» → **Disable workflow**.
