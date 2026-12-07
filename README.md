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

Días laborables, desde las 10:00 de España, con una pausa aleatoria de 30 a 90 segundos entre
correos: 20 el miércoles 9/12, 50 el jueves 10, 100 el viernes 11 y hasta 150 al día desde el
lunes 14. No envía nada si el fichero `estado/autorizado` no dice `si`.

## Paradas automáticas

Se para sola, y avisa por correo, si los rebotes de un día pasan del 5 % o si Zoho rechaza envíos.
No vuelve a enviar hasta que se reanude a mano (Actions → Run workflow → `reanudar`). Rebotes y bajas no reciben nada más. Las
respuestas automáticas («fuera de la oficina») no cuentan como baja.

## Secretos que necesita (Settings → Secrets and variables → Actions)

`ZOHO_APP_PASSWORD`, `CAMPANA_CLAVE` y `CAMPANA_AVISOS_A`.

## Parar a mano

Actions → «Campaña Navidad 2026» → «…» → **Disable workflow**.
