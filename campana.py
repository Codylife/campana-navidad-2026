#!/usr/bin/env python3
"""Campaña de Navidad 2026 a asociaciones, desde asociaciones@codylife.net (Zoho Europa).

Ver README.md. Resumen de las órdenes:

  importar <carpeta_csv>   Crea contactos.csv.enc a partir de DIA1…DIA8 (solo en local).
  prueba <plantilla> <destino>...   Envía un correo de prueba a direcciones dadas (no toca el estado).
  prueba-avisos            UN correo de prueba a CAMPANA_AVISOS_A y lectura del buzón (nunca a asociaciones).
  dia                      El envío del día: cupo según el calendario, pausas, buzón y paradas.
  buzon                    Solo lee el buzón y actualiza rebotes/bajas.
  estado                   Recuentos (nunca direcciones).
  reanudar                 Quita una parada automática (decisión del responsable).

Reglas que este fichero garantiza:
  · Un correo por asociación, con un solo destinatario en el To. Nunca copia oculta.
  · Nada a asociaciones si el fichero `autorizado` del estado no dice exactamente «si».
  · Rebotes, bajas y respuestas humanas no vuelven a recibir nada (lista de supresión).
  · Se para sola, y avisa, si los buzones inexistentes o llenos pasan del 10 % del día (y son 4 o
    más), o al primer rechazo por spam o bloqueo, o si Zoho rechaza envíos.
  · La contraseña y la clave nunca se imprimen; los contactos y el registro solo existen
    cifrados en disco (se descifran en memoria).
  · En la salida (logs de GitHub Actions) solo hay recuentos, nunca direcciones.

La dirección que recibe los avisos NO está escrita aquí: se lee de CAMPANA_AVISOS_A.
"""
import csv
import datetime as dt
import email
import email.policy
import imaplib
import io
import ipaddress
import json
import os
import random
import re
import smtplib
import ssl
import subprocess
import sys
import time
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr, parsedate_to_datetime
from zoneinfo import ZoneInfo

AQUI = os.path.dirname(os.path.abspath(__file__))
REMITE = 'asociaciones@codylife.net'
DE = 'Codylife <asociaciones@codylife.net>'
ASUNTO = '¿Llevan vuestros socios identificación de emergencia?'
SMTP_HOST, SMTP_PUERTO = 'smtppro.zoho.eu', 465
IMAP_HOST, IMAP_PUERTO = 'imappro.zoho.eu', 993
TZ = ZoneInfo('Europe/Madrid')

# Ritmo del 11/12/2026, tras el bloqueo de Zoho por velocidad (50 en menos de una hora).
# Laborables de 9:00 a 20:00 de España y nunca más de 15 por hora (pausa mínima de 240 s).
# El cupo sube un escalón por día SOLO si el anterior no tuvo rechazos ni avisos de Zoho.
ESCALA = [30, 60]
# Decisión de Juan (16/12/2026): 100 al día desde el viernes 18 SOLO si el jueves 17 se envió y no hubo
# ningún rechazo ni aviso de Zoho. Si lo hubo, se queda en 60. Una incidencia posterior también baja a 60.
SUBIDA = 100
# Decisión de Juan (22/12/2026): 110 al día desde la tanda de las 13:00 del 22/12, mismos días de envío, para
# tener margen antes del 7/01. Solo si sigue sin incidencias (si las hay, 60 como siempre).
SUBIDA_22 = 110
DIA_SUBIDA_22 = dt.date(2026, 12, 22)
# Decisión de Juan (23/12/2026, tras la tercera parada): 60 al día hasta el final, haya o no incidencias.
DIA_VUELTA_60 = dt.date(2026, 12, 23)
DIA_EXAMEN = dt.date(2026, 12, 17)
PRIMER_DIA = dt.date(2026, 12, 14)
ULTIMO_DIA = dt.date(2027, 1, 7)       # el cupón NAVIDAD20 caduca el 8/01
HORA_INICIO = dt.time(9, 0)
HORA_TOPE = dt.time(20, 0)             # no se empieza un correo después de esta hora
PAUSA = (240, 255)                     # segundos, aleatoria entre correos: 14-15 por hora
LIMITE_TANDA_MIN = 305                 # el trabajo de Actions muere a las 6 h
# Freno por rebotes (decisión de Juan, 16/12/2026). Buzón inexistente o lleno: para si supera el 10 %
# del día Y son al menos 4. Devuelto que no se entiende: el límite de antes, el 5 %.
# Spam, bloqueo, reputación o aviso de Zoho: para al primero (ver tipo_devuelto).
UMBRAL_BUZON = 0.10
MINIMO_BUZON = 4
UMBRAL_DUDOSOS = 0.05
MINIMO_DENOMINADOR = 20                # con pocos envíos, 1 dudoso no es un 50 %
CADA_N_BUZON = 5                       # leer el buzón cada N envíos (unos 20 minutos)
FESTIVOS = {dt.date(2026, 12, 25), dt.date(2027, 1, 1), dt.date(2027, 1, 6)}
# Decisión de Juan (16/12/2026): clubes no envía hasta el 11/01, así que asociaciones sigue desde el
# jueves 17/12 a las 9:00. Además de fines de semana y festivos, nada el 24 ni el 31 de diciembre.
DIAS_SIN_ENVIO = {dt.date(2026, 12, d) for d in (15, 16, 24, 31)}

EN_ACTIONS = os.environ.get('GITHUB_ACTIONS') == 'true'


class Parada(Exception):
    """Algo exige parar la campaña entera hasta que se reanude a mano."""


# ─── Secretos y cifrado ────────────────────────────────────────────────────────────────────

def contrasena_zoho():
    v = os.environ.get('ZOHO_APP_PASSWORD')
    if v:
        return v.strip()
    ruta = os.path.expanduser(os.environ.get('ZOHO_PW_FILE', '~/.pw/zoho'))
    with open(ruta, encoding='utf-8') as f:
        return f.read().strip()


def _clave_env():
    """openssl lee la clave de una variable de entorno: nunca va en la línea de órdenes."""
    if not os.environ.get('CAMPANA_CLAVE'):
        ruta = os.path.expanduser(os.environ.get('CAMPANA_CLAVE_FILE', '~/.pw/campana-asociaciones'))
        with open(ruta, encoding='utf-8') as f:
            os.environ['CAMPANA_CLAVE'] = f.read().strip()
    return os.environ


OPENSSL = ['openssl', 'enc', '-aes-256-cbc', '-pbkdf2', '-iter', '200000', '-pass', 'env:CAMPANA_CLAVE']


def dir_estado():
    return os.environ.get('CAMPANA_ESTADO', os.path.join(AQUI, 'estado'))


def leer_cifrado(nombre):
    ruta = os.path.join(dir_estado(), nombre + '.enc')
    if not os.path.exists(ruta):
        return None
    r = subprocess.run(OPENSSL + ['-d', '-in', ruta], capture_output=True, env=_clave_env())
    if r.returncode != 0:
        raise SystemExit(f'No se pudo descifrar {nombre}.enc (¿clave equivocada?)')
    return r.stdout.decode('utf-8')


def escribir_cifrado(nombre, texto):
    os.makedirs(dir_estado(), exist_ok=True)
    ruta = os.path.join(dir_estado(), nombre + '.enc')
    tmp = ruta + '.tmp'
    r = subprocess.run(OPENSSL + ['-salt', '-out', tmp], input=texto.encode('utf-8'),
                       capture_output=True, env=_clave_env())
    if r.returncode != 0:
        raise SystemExit(f'No se pudo cifrar {nombre}')
    os.replace(tmp, ruta)


def leer_csv(nombre):
    t = leer_cifrado(nombre)
    return list(csv.DictReader(io.StringIO(t))) if t else []


def escribir_csv(nombre, filas, campos):
    b = io.StringIO()
    w = csv.DictWriter(b, fieldnames=campos, lineterminator='\n')
    w.writeheader()
    w.writerows(filas)
    escribir_cifrado(nombre, b.getvalue())


C_CONTACTOS = ['orden', 'email', 'nombre', 'tema', 'provincia', 'plantilla', 'fichero']
C_REGISTRO = ['fecha_hora', 'dia', 'email', 'plantilla', 'resultado', 'detalle']
C_SUPRESION = ['email', 'motivo', 'fecha_hora']

MOTIVOS_REBOTE = ('rebote', 'rechazo', 'rebote-dudoso', 'bloqueo', 'buzon-lleno')
# Decisión de Juan (23/12): dirección que no existe, mala para siempre. Buzón lleno: UN reintento a los
# 3 días y, si vuelve a rebotar, mala. Una BAJA o una respuesta manda siempre sobre «buzón lleno».
DIAS_REINTENTO = 3


class Estado:
    def __init__(self):
        self.contactos = leer_csv('contactos')
        self.registro = leer_csv('registro')
        self.supresion = leer_csv('supresion')
        t = leer_cifrado('control')
        self.control = json.loads(t) if t else {'parado': False, 'motivo': '', 'uidvalidity': None,
                                                 'ultimo_uid': 0, 'automaticas': 0}

    def guardar(self):
        escribir_csv('registro', self.registro, C_REGISTRO)
        escribir_csv('supresion', self.supresion, C_SUPRESION)
        escribir_cifrado('control', json.dumps(self.control, ensure_ascii=False, indent=1))
        persistir()

    def suprimidos(self):
        return {s['email'] for s in self.supresion}

    def suprimir(self, correo, motivo):
        correo = correo.lower()
        previa = next((s for s in self.supresion if s['email'] == correo), None)
        if previa and previa['motivo'] == 'buzon-lleno':
            if motivo == 'buzon-lleno':
                if self.veces_enviado(correo) < 2:
                    return False                   # otro aviso del mismo envío: sigue esperando su reintento
                motivo = 'rebote'                  # ya se reintentó y sigue lleno: mala
            previa.update(motivo=motivo, fecha_hora=ahora().isoformat(timespec='seconds'))
            return True
        if not previa:
            self.supresion.append({'email': correo, 'motivo': motivo, 'fecha_hora': ahora().isoformat(timespec='seconds')})
            return True
        return False

    def veces_enviado(self, correo):
        return sum(1 for r in self.registro if r['email'] == correo and r['resultado'] in ('enviado', 'rechazado'))

    def reintentos(self):
        """Buzones llenos hace 3 días o más a los que solo se ha escrito una vez."""
        limite = (ahora() - dt.timedelta(days=DIAS_REINTENTO)).isoformat(timespec='seconds')
        return {s['email'] for s in self.supresion if s['motivo'] == 'buzon-lleno'
                and s['fecha_hora'] <= limite and self.veces_enviado(s['email']) == 1}

    def ya_tratados(self):
        """Direcciones a las que ya se intentó enviar (enviado o rechazado): no se repiten nunca."""
        return {r['email'] for r in self.registro if r['resultado'] in ('enviado', 'rechazado')}

    def enviados(self):
        return {r['email']: r['dia'] for r in self.registro if r['resultado'] in ('enviado', 'rechazado')}

    def pendientes(self):
        quitar = (self.ya_tratados() | self.suprimidos()) - self.reintentos()
        return [c for c in sorted(self.contactos, key=lambda c: int(c['orden'])) if c['email'] not in quitar]

    def motivo_para_no_subir(self):
        """'' si el día de examen fue limpio; si no, por qué el cupo se queda en 60."""
        d = DIA_EXAMEN.isoformat()
        if not any(r['dia'] == d for r in self.registro):
            return f'el {DIA_EXAMEN:%d/%m} no se ha enviado nada'
        n = sum(1 for r in self.registro if r['dia'] == d and r['resultado'] == 'rechazado')
        if n:
            return f'Zoho rechazó {n} envío(s) el {DIA_EXAMEN:%d/%m}'
        malos = sorted({x for x in self.control.get('incidencias', []) if x >= d})
        if malos:
            return 'hubo un rechazo, bloqueo o aviso de Zoho (día de envío: ' + ', '.join(malos) + ')'
        return ''

    def hechos_hoy(self, dia):
        return sum(1 for r in self.registro if r['dia'] == dia.isoformat() and r['resultado'] in ('enviado', 'rechazado'))

    def rebotes_de(self, dia):
        """Rebotes (por buzón o rechazados por Zoho) de los envíos de ese día, y cuántos se intentaron."""
        d = dia.isoformat()
        intentados = {r['email'] for r in self.registro if r['dia'] == d and r['resultado'] in ('enviado', 'rechazado')}
        # Un buzón lleno de otro día no cuenta como rebote del día en que se le reintenta.
        rebotes = {s['email'] for s in self.supresion if s['motivo'] in MOTIVOS_REBOTE
                   and (s['motivo'] != 'buzon-lleno' or s['fecha_hora'][:10] >= d)} & intentados
        return len(rebotes), len(intentados)

    def dudosos_de(self, dia):
        d = dia.isoformat()
        return len({s['email'] for s in self.supresion if s['motivo'] == 'rebote-dudoso'}
                   & {r['email'] for r in self.registro if r['dia'] == d})


def persistir():
    """En Actions, sube el estado cifrado a su rama para que un corte no provoque reenvíos."""
    if os.environ.get('CAMPANA_GIT_PUSH') != '1':
        return
    d = dir_estado()

    def run(*a):
        return subprocess.run(['git', '-C', d, *a], capture_output=True)
    run('add', '-A', '.')
    if run('diff', '--cached', '--quiet').returncode != 0:
        run('commit', '-q', '-m', f'estado {ahora():%Y-%m-%d %H:%M}')
    for _ in range(3):
        if run('push', '-q').returncode == 0:
            return
        time.sleep(5)
    print('AVISO: no se pudo subir el estado a GitHub (se reintenta al final).')


def ahora():
    return dt.datetime.now(TZ)


# ─── Composición y envío ───────────────────────────────────────────────────────────────────

def componer(destino, plantilla):
    html = open(os.path.join(AQUI, f'correo-{plantilla}.html'), encoding='utf-8').read()
    texto = open(os.path.join(AQUI, f'correo-{plantilla}.txt'), encoding='utf-8').read()
    m = EmailMessage()
    m['From'] = DE
    m['To'] = destino                     # un único destinatario, siempre
    m['Reply-To'] = REMITE
    m['Subject'] = ASUNTO
    m['Date'] = formatdate(localtime=True)
    m['Message-ID'] = make_msgid(domain='codylife.net')
    m['List-Unsubscribe'] = f'<mailto:{REMITE}?subject=BAJA>'
    m.set_content(texto)
    m.add_alternative(html, subtype='html')
    return m


def conectar_smtp():
    s = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PUERTO, timeout=60, context=ssl.create_default_context())
    s.login(REMITE, contrasena_zoho())
    return s


def enviar_uno(destino, plantilla):
    """Devuelve ('enviado'|'rechazado', detalle). Lanza Parada si Zoho no deja enviar."""
    m = componer(destino, plantilla)
    ultimo = None
    for intento in (1, 2):
        try:
            with conectar_smtp() as s:
                s.send_message(m, from_addr=REMITE, to_addrs=[destino])
            return 'enviado', ''
        except smtplib.SMTPRecipientsRefused as e:
            codigo, texto = next(iter(e.recipients.values())) if e.recipients else (0, b'')
            # 5.1.7 y 5.1.8 son bloqueo del REMITENTE; sin 5.1.x, límite o bloqueo: no es el destinatario
            if not re.search(rb'\b5\.1\.(?![78]\b)\d', texto or b'') or re.search(rb'\bblocked\b|spam', texto, re.I):
                raise Parada(f'Zoho rechaza el envío ({codigo})')
            return 'rechazado', f'destinatario rechazado {codigo}'
        except smtplib.SMTPAuthenticationError as e:
            raise Parada(f'Zoho rechaza el inicio de sesión ({e.smtp_code})')
        except smtplib.SMTPSenderRefused as e:
            raise Parada(f'Zoho rechaza el remitente ({e.smtp_code})')
        except smtplib.SMTPResponseException as e:
            raise Parada(f'Zoho rechaza el envío ({e.smtp_code})')     # sin reintentos
        except (smtplib.SMTPException, OSError) as e:
            ultimo = f'fallo de conexión con Zoho ({type(e).__name__})'
        if intento == 1:
            time.sleep(30)
    raise Parada(ultimo)


def avisar(asunto, cuerpo):
    """Aviso al responsable. Si ni eso se puede mandar, el proceso acaba en error y GitHub avisa."""
    destino = os.environ.get('CAMPANA_AVISOS_A', '').strip()
    if not destino:
        print(f'SIN DESTINO DE AVISOS (CAMPANA_AVISOS_A vacía): {asunto}')
        return False
    m = EmailMessage()
    m['From'] = DE
    m['To'] = destino
    m['Subject'] = f'[Campaña asociaciones] {asunto}'
    m['Date'] = formatdate(localtime=True)
    m['Message-ID'] = make_msgid(domain='codylife.net')
    m.set_content(cuerpo + '\n\n— campana-navidad-2026/campana.py')
    try:
        with conectar_smtp() as s:
            s.send_message(m)
        print(f'Aviso enviado: {asunto}')
        return True
    except Exception as e:  # noqa: BLE001
        print(f'NO SE PUDO ENVIAR EL AVISO ({type(e).__name__}): {asunto}')
        return False


# ─── Lectura del buzón ─────────────────────────────────────────────────────────────────────

RE_AUTO_ASUNTO = re.compile(
    r'fuera de (la )?oficina|out of (the )?office|auto.?reply|autorespuesta|respuesta autom[aá]tica|'
    r'automatic reply|r[ée]ponse automatique|resposta autom[aàá]tica|'
    r'vacaciones|ausente|absent|abwesenheit|automatische antwort', re.I)
RE_REBOTE_ASUNTO = re.compile(
    r'undeliver|delivery status notification \(failure\)|delivery failure|'
    r'mail delivery (failed|failure|subsystem)|returned mail|failure notice|no se (ha )?pod(i|í)do entregar|'
    r'no entregado|error de entrega|non remis|nicht zustellbar', re.I)
RE_RETRASO = re.compile(r'delay|retras|warning', re.I)
RE_CORREO = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}')
RE_CITA = re.compile(r'^(>|-{2,}\s*(original|mensaje original)|_{5,}|el .{0,80} escribi[oó]|on .{0,80} wrote|'
                     r'de:\s|from:\s|enviado el:|sent:\s)', re.I)


def _contenido(p):
    try:
        c = p.get_content()
    except Exception:  # noqa: BLE001
        c = (p.get_payload(decode=True) or b'').decode('utf-8', 'replace')
    if isinstance(c, bytes):
        c = c.decode('utf-8', 'replace')
    return str(c)


def texto_de(msg):
    partes = []
    for p in msg.walk():
        ct = p.get_content_type()
        if p.get_content_maintype() == 'multipart' or ct == 'message/rfc822':
            continue
        if ct == 'message/delivery-status':
            partes.append(str(p))
        elif ct in ('text/plain', 'text/html', 'text/rfc822-headers'):
            c = _contenido(p)
            partes.append(re.sub(r'<[^>]+>', ' ', c) if ct == 'text/html' else c)
    for p in msg.walk():
        if p.get_content_type() == 'message/rfc822':
            partes.append(str(p))
    return '\n'.join(partes)


def texto_propio(msg):
    """Lo que escribió quien responde, sin la cita de nuestro correo (que también dice BAJA)."""
    cuerpo = None
    for p in msg.walk():
        if p.get_content_type() == 'text/plain':
            cuerpo = _contenido(p)
            break
    if cuerpo is None:
        for p in msg.walk():
            if p.get_content_type() == 'text/html':
                cuerpo = re.sub(r'<br\s*/?>|</p>|</div>', '\n', _contenido(p), flags=re.I)
                cuerpo = re.sub(r'<blockquote.*', '', cuerpo, flags=re.S | re.I)
                cuerpo = re.sub(r'<[^>]+>', ' ', cuerpo)
                break
    lineas = []
    for l in str(cuerpo or '').splitlines():
        if RE_CITA.match(l.strip()):
            break
        lineas.append(l)
    return '\n'.join(lineas)


RE_DE_ZOHO = re.compile(r'@([a-z0-9\-]+\.)*(zoho|zohocorp|zohoaccounts|zohomail)\.(com|eu|in)$')
RE_BLOQUEO = re.compile(r'5\.4\.6|rate (limit )?exceed|limit exceed|unblock|outgoing[^\n]{0,40}block', re.I)

# Avisos de seguridad de la cuenta que NO paran (decisión de Juan, 14/12/2026: el alta del alias
# clubes@ paró la campaña). Lista cerrada: solo este remitente y solo estos asuntos. Cualquier otro
# aviso de Zoho, o uno de estos que hable de bloqueo, límite o algo sospechoso, sigue parando.
SEGURIDAD_DE = 'noreply@zohoaccounts.eu'
RE_SEGURIDAD = re.compile(
    r'(agregado|añadido|added)\b.{0,40}(direcci[oó]n de correo|email address|alias)'
    r'|contraseñas? (espec[ií]ficas? )?de (la )?aplicaci[oó]n|app(lication)?[- ](specific )?password'
    r'|\bMFA\b|multi-?factor|dos factores|dos pasos|two-?(factor|step)', re.I)
RE_SEGURIDAD_NO = re.compile(
    r'bloque|block|suspen|restring|restric|l[ií]mit|sospech|suspicious|unusual|inusual|inhabitual'
    r'|desactiv|deshabilit|inhabilit|disabl|deactiv|saliente|outgoing|rechaz|reject|fallid|fail'
    r'|intento|attempt|spam|elimin|delet|cerrad|closed', re.I)
RE_CUERPO_NO = re.compile(
    r'saliente[^\n]{0,40}bloque'
    r'|(cuenta|correo|env[ií]o)s?[^\n.]{0,40}(est[aá]n?|sido|queda(do)?) (temporalmente )?(bloquead|suspendid|restringid)'
    r'|(account|mail|sending)[^\n.]{0,40}(is|are|been|was) (temporarily )?(block|suspend|restrict)', re.I)


def es_aviso_de_seguridad(de, asunto, texto):
    return (de == SEGURIDAD_DE and RE_SEGURIDAD.search(asunto) is not None
            and not RE_SEGURIDAD_NO.search(asunto) and not RE_CUERPO_NO.search(texto))


# Accesos a la cuenta: «… was recently accessed via IMAP» e inicios de sesión (decisión de Juan,
# 15/12/2026). Suele ser este motor leyendo el buzón desde GitHub Actions. Solo se ignoran si TODAS
# las IP del aviso son de GitHub Actions (que vive en Azure); con una IP de fuera, sin IP o si no se
# puede comprobar, paran como cualquier otro aviso de Zoho.
RE_ACCESO = re.compile(r'\baccess(ed)?\b.{0,40}\bIMAP\b|\bIMAP\b.{0,40}\baccess'
                       r'|\bacce(so|dido|di[oó])\b.{0,60}\bIMAP\b'
                       r'|inici(o|ado|ó) (de )?sesi[oó]n|\bsign(ed)?[- ]?in\b|\blog(ged)?[- ]?in\b', re.I)


def ips_de(texto):
    ips = set()
    for t in re.findall(r'[0-9a-fA-F:.]+', texto):
        t = t.strip('.') if t.count(':') >= 3 else t.strip('.:')
        if t.count('.') == 3 or t.count(':') >= 3:
            try:
                ips.add(ipaddress.ip_address(t))
            except ValueError:
                pass
    return ips


def _en_redes(ip, redes):
    return any(ip in ipaddress.ip_network(r) for r in redes)


def redes_github_guardadas():
    try:
        with open(os.path.join(AQUI, 'ips-github-actions.txt'), encoding='utf-8') as f:
            return f.read().split()
    except OSError:
        return []


def redes_github_en_vivo():
    try:
        with urllib.request.urlopen('https://api.github.com/meta', timeout=15) as r:
            return json.load(r)['actions']
    except Exception:  # noqa: BLE001
        return []


def son_de_github(ips):
    """Primero la lista guardada (la API limita por IP y los runners la comparten); si no, la de hoy."""
    if not ips:
        return False
    fuera = [ip for ip in ips if not _en_redes(ip, redes_github_guardadas())]
    if not fuera:
        return True
    vivas = redes_github_en_vivo()
    return all(_en_redes(ip, vivas) for ip in fuera)


# ─── Qué dice cada correo devuelto (decisión de Juan, 16/12/2026) ──────────────────────────
# «buzon»: no existe o está lleno. «bloqueo»: spam, reputación o bloqueo; para al primero.
# «dudoso»: no se entiende; conserva el límite de antes. Si hay señales de las dos cosas, es bloqueo.
# 22/12 (Juan): una dirección muerta («Relay access denied», 5.1.1, user unknown, does not exist) es rebote
# aunque venga con un código 5.7.x; solo para una señal real (palabras de spam, bloqueo, lista negra,
# reputación, política, límite) o un código de bloqueo SIN señal de dirección muerta.
RE_D_BLOQUEO = re.compile(
    r'\b5\.7\.\d+|\b5\.1\.[78]\b|\b5\.4\.6\b|\b550[- ]+SC-00\d')
RE_D_BLOQUEO_PALABRAS = re.compile(
    r'\bspam|\bjunk\b|black ?list|block ?list|\bunblock|\bblock(ed|ing)?\b|\bbloque(o|ad[oa])\b|reputa[tc]i[oó]?n?'
    r'|unsolicited|\bbulk\b|\bpolicy\b|\bpol[ií]tica\b|\b(rate|sending|hourly|daily) limit|too many|throttl|\babus'
    r'|\bRBL\b|DNSBL|\bSPF\b|\bDKIM\b|\bDMARC\b|unauthenticated|suspicious|\bvirus|\bmalware|\bphish'
    r'|content (was )?reject|\bbanned\b|\bsuspended sender|\bS31[45]0\b', re.I)
RE_D_LISTAS = re.compile(r'spamhaus|spamcop', re.I)
# Microsoft 365 cuando el dominio del destinatario no tiene ningún buzón dado de alta (22/12, paró
# asociaciones): dice «unauthenticated», pero es un destino muerto, no un bloqueo de nuestro envío.
RE_D_SIN_BUZONES = re.compile(r'no mail-enabled subscriptions', re.I)
RE_D_BUZON = re.compile(
    r'\b5\.1\.(1|10)\b|\b5\.2\.2\b'
    r'|user unknown|unknown (user|recipient|mailbox|address)|(user|recipient|mailbox|address) unknown'
    r'|no such (user|recipient|mailbox|address|person)|no mailbox here|invalid (recipient|mailbox)'
    r'|\b(user|mailbox|address|account|recipient)\b[^\n]{0,80}?\b(not found|does ?n.?t exist|does not exist|'
    r'unavailable|couldn.t be found|could not be found|is disabled|is inactive)'
    r'|(mailbox|inbox|buz[oó]n)( is| est[aá])? (full|lleno)|over ?quota|quota (is )?exceeded|exceeded[^\n]{0,30}quota'
    r'|out of storage|(buz[oó]n|usuario|direcci[oó]n|cuenta)\b[^\n]{0,60}\bno existe'
    r'|relay access denied|relaying denied|relay not permitted', re.I)
RE_D_LLENO = re.compile(
    r'\b[45]\.2\.2\b|(mailbox|inbox|buz[oó]n)( is| est[aá])? (full|lleno)|over ?quota|quota (is )?exceeded'
    r'|exceeded[^\n]{0,30}quota|out of storage|insufficient (system )?storage', re.I)
RE_D_COPIA = re.compile(r'^\s*-{3,}.*(copy|copia|original|returned|header|message).*$|^(return-path|received):'
                       r'|original message headers:', re.I | re.M)     # Microsoft 365 pega ahí NUESTRAS cabeceras (23/12)
# Zoho antepone a CUALQUIER rechazo una frase de relleno: «The reason for rejection can include email policies or
# restrictions, anti-spam policies, and invalid email address or domain». No dice nada de este correo, y paró la
# campaña el 23/12 por un buzón de Hotmail que no existe. Se quita: manda lo que dijo el servidor del destinatario.
RE_D_GENERICO = re.compile(r'(the )?reasons? for (the )?(rejection|delay|failure|delivery failure) (can|may|could|might) (include|be)\b[^.]*\.', re.I)
RE_D_SERVIDOR = re.compile(r'\b[\w\-]+(\.[\w\-]+)*\.[a-z]{2,}\b', re.I)


def diagnostico_de(msg):
    """Solo el motivo de la devolución: nunca la copia de nuestro correo, que habla de SPF y DKIM."""
    partes = []

    def ver(p):
        ct = p.get_content_type()
        if ct in ('message/rfc822', 'text/rfc822-headers'):
            return
        if ct == 'message/delivery-status':
            partes.append(re.split('original message headers:', str(p), maxsplit=1, flags=re.I)[0])
        elif p.is_multipart():
            for h in p.get_payload():
                ver(h)
        elif ct in ('text/plain', 'text/html'):
            c = _contenido(p)
            partes.append(RE_D_COPIA.split(re.sub(r'<[^>@]+>', ' ', c) if ct == 'text/html' else c, maxsplit=1)[0])
    ver(msg)
    return RE_D_GENERICO.sub(' ', re.sub(r'\s+', ' ', ' '.join(partes)))


def es_devuelto(msg):
    de = parseaddr(str(msg.get('From', '')))[1].lower()
    return (msg.get_content_type() == 'multipart/report'
            and 'delivery-status' in str(msg.get('Content-Type', '')).lower()) \
        or re.match(r'(mailer-daemon|postmaster|mail-daemon|mailerdaemon)@', de) is not None \
        or RE_REBOTE_ASUNTO.search(str(msg.get('Subject', ''))) is not None


def tipo_devuelto(msg):
    """'buzon' (no existe) | 'lleno' | 'bloqueo' | 'dudoso' de un correo devuelto."""
    t = diagnostico_de(msg)
    if RE_D_LISTAS.search(t):
        return 'bloqueo'
    if RE_D_SIN_BUZONES.search(t):
        return 'buzon'
    t = RE_D_SERVIDOR.sub(' ', RE_CORREO.sub(' ', t))     # «mx.antispam.example» no es un rechazo por spam
    if RE_D_BLOQUEO_PALABRAS.search(t):
        return 'bloqueo'
    if RE_D_LLENO.search(t):
        return 'lleno'
    if RE_D_BUZON.search(t):
        return 'buzon'
    return 'bloqueo' if RE_D_BLOQUEO.search(t) else 'dudoso'


MOTIVO_DEVUELTO = {'buzon': 'rebote', 'lleno': 'buzon-lleno', 'dudoso': 'rebote-dudoso', 'bloqueo': 'bloqueo'}


def clasificar(msg, conocidos):
    """('rebote'|'automatica'|'baja'|'respuesta'|'otro', [correos])

    `conocidos` = direcciones a las que se ha intentado enviar: solo esas cuentan.
    """
    de = parseaddr(str(msg.get('From', '')))[1].lower()
    asunto = str(msg.get('Subject', ''))
    es_dsn = msg.get_content_type() == 'multipart/report' and \
        'delivery-status' in str(msg.get('Content-Type', '')).lower()
    de_sistema = re.match(r'(mailer-daemon|postmaster|mail-daemon|mailerdaemon)@', de) is not None

    de_zoho = RE_DE_ZOHO.search(de) is not None and de not in conocidos
    # «Mailbox is full / Blocks limit exceeded» es un buzón lleno, no un límite de Zoho.
    buzon = es_devuelto(msg) and tipo_devuelto(msg) in ('buzon', 'lleno')
    if de_zoho and not buzon and RE_BLOQUEO.search(asunto + '\n' + texto_de(msg)):
        return 'zoho', []
    if de_zoho and RE_ACCESO.search(asunto):
        texto = texto_de(msg)
        propio_motor = (not RE_SEGURIDAD_NO.search(asunto) and not RE_CUERPO_NO.search(texto)
                        and son_de_github(ips_de(texto)))
        return ('otro' if propio_motor else 'zoho'), []
    if de_zoho and es_aviso_de_seguridad(de, asunto, texto_de(msg)):
        return 'otro', []
    if de_zoho and not (es_dsn or de_sistema):
        return 'zoho', []

    if es_dsn or de_sistema or RE_REBOTE_ASUNTO.search(asunto):
        fallidos, retrasados = set(), False
        if es_dsn:
            for p in msg.walk():
                if p.get_content_type() == 'message/delivery-status':
                    bloques = p.get_payload() if isinstance(p.get_payload(), list) else []
                    for b in bloques:
                        accion = str(b.get('Action', '')).lower()
                        rcpt = str(b.get('Final-Recipient', '') or b.get('Original-Recipient', ''))
                        if accion.startswith('failed'):
                            fallidos |= {x.lower() for x in RE_CORREO.findall(rcpt)}
                        elif accion.startswith('delayed'):
                            retrasados = True
            if not fallidos and retrasados:
                return 'otro', []
        for h in msg.get_all('X-Failed-Recipients', []) or []:
            fallidos |= {x.lower() for x in RE_CORREO.findall(str(h))}
        if not fallidos:
            if RE_RETRASO.search(asunto) and not RE_REBOTE_ASUNTO.search(asunto):
                return 'otro', []
            fallidos = {x.lower() for x in RE_CORREO.findall(texto_de(msg))}
        fallidos &= conocidos
        return ('rebote', sorted(fallidos)) if fallidos else ('otro', [])

    auto = str(msg.get('Auto-Submitted', 'no')).strip().lower()
    if auto not in ('', 'no') or msg.get('X-Autoreply') or msg.get('X-Autorespond') \
            or str(msg.get('Precedence', '')).strip().lower() in ('auto_reply', 'bulk', 'junk', 'list') \
            or RE_AUTO_ASUNTO.search(asunto):
        return 'automatica', []

    if de in conocidos:
        quien = [de]
    else:
        # Responde otra dirección de la asociación: se busca la nuestra en lo que cita.
        quien = sorted({x.lower() for x in RE_CORREO.findall(texto_de(msg))} & conocidos)
        if not quien:
            return 'otro', []
    propio = texto_propio(msg) + '\n' + asunto
    if re.search(r'\bbaja\b', propio, re.I):
        return 'baja', quien
    return 'respuesta', quien   # dudosa: cuenta como baja (decisión del responsable)


def destinatarios_devuelto(msg):
    """A quién iba el correo devuelto: el informe DSN o X-Failed-Recipients; si no, el motivo. Vacío si no se sabe."""
    d = set()
    for p in msg.walk():
        if p.get_content_type() == 'message/delivery-status':
            for b in (p.get_payload() if isinstance(p.get_payload(), list) else []):
                d |= {x.lower() for x in RE_CORREO.findall(
                    str(b.get('Final-Recipient', '') or b.get('Original-Recipient', '')))}
    for h in msg.get_all('X-Failed-Recipients', []) or []:
        d |= {x.lower() for x in RE_CORREO.findall(str(h))}
    if not d:
        d = {x.lower() for x in RE_CORREO.findall(diagnostico_de(msg))}
    return {x for x in d if not re.search(r'@(codylife\.(net|com)|([\w-]+\.)*zoho\.\w+)$', x)
            and not re.match(r'(mailer-daemon|postmaster|mail-daemon|mailerdaemon)@', x)}


def es_de_mi_lista(est, msg, conocidos):
    """El buzón es COMPARTIDO entre clubes y asociaciones (dos paradas falsas, 22/12): un rebote solo
    cuenta para parar si iba a alguien de la lista de ESTA campaña. Si no se sabe a quién iba, cuenta."""
    dest = destinatarios_devuelto(msg)
    lista = ({x.lower() for x in conocidos} | {c['email'].lower() for c in est.contactos}
             | {s['email'].lower() for s in est.supresion})
    return not dest or bool(dest & lista)


def tratar(est, msg, conocidos, cuenta):
    """Aplica lo que dice un correo del buzón: rebote, BAJA y respuesta suprimen."""
    clase, quienes = clasificar(msg, conocidos)
    cuenta[clase] += 1
    motivo = {'rebote': 'rebote', 'baja': 'baja', 'respuesta': 'respuesta'}.get(clase)
    if clase != 'zoho' and es_devuelto(msg):
        tipo = tipo_devuelto(msg)
        cuenta['bloqueo'] += tipo == 'bloqueo' and es_de_mi_lista(est, msg, conocidos)
        if clase == 'rebote':
            motivo = MOTIVO_DEVUELTO[tipo]
    for q in quienes:
        if motivo and est.suprimir(q, motivo):
            cuenta['nuevos_suprimidos'] += 1


class CarpetaIlegible(Exception):
    """No se pudo abrir una carpeta del buzón: se para en error, nunca se da por vacía."""


# Zoho reparte los devueltos; desde el 23/12 un filtro de Juan los lleva a «Rebotes».
CARPETAS = ('INBOX', 'Notification', 'Correo no deseado', 'Rebotes')


def leer_buzon(est):
    """Procesa los correos nuevos (en solo lectura: no los marca como leídos). Devuelve recuentos."""
    conocidos = set(est.enviados())
    cuenta = {'zoho': 0, 'bloqueo': 0, 'rebote': 0, 'baja': 0, 'respuesta': 0, 'automatica': 0, 'otro': 0,
              'nuevos_suprimidos': 0}
    im = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PUERTO, ssl_context=ssl.create_default_context())
    try:
        im.login(REMITE, contrasena_zoho())
        for carpeta in CARPETAS:
            # INBOX conserva su marca de siempre; las demás, cada una la suya.
            marca = est.control if carpeta == 'INBOX' else \
                est.control.setdefault('carpetas', {}).setdefault(carpeta, {'uidvalidity': None, 'ultimo_uid': 0})
            if im.select(f'"{carpeta}"', readonly=True)[0] != 'OK':
                raise CarpetaIlegible(carpeta)
            _, v = im.response('UIDVALIDITY')
            uidvalidity = v[0].decode() if v and v[0] else None
            if marca.get('uidvalidity') != uidvalidity:
                marca['ultimo_uid'] = 0
            desde = marca.get('ultimo_uid', 0)
            # La primera vez que se abre una carpeta nueva, solo lo llegado desde que empezó la campaña.
            criterio = f'UID {desde + 1}:*' if desde or carpeta == 'INBOX' else f'SINCE {PRIMER_DIA:%d-%b-%Y}'
            ok, datos = im.uid('search', None, criterio)
            if ok != 'OK':
                raise CarpetaIlegible(carpeta)
            for uid in sorted(int(u) for u in (datos[0] or b'').split() if int(u) > desde):
                _, d = im.uid('fetch', str(uid), '(BODY.PEEK[])')
                crudo = next((x[1] for x in d if isinstance(x, tuple)), None)
                if crudo:
                    tratar(est, email.message_from_bytes(crudo, policy=email.policy.default), conocidos, cuenta)
                marca['ultimo_uid'] = max(marca.get('ultimo_uid', 0), uid)
            marca['uidvalidity'] = uidvalidity
        est.control['automaticas'] = est.control.get('automaticas', 0) + cuenta['automatica']
    finally:
        try:
            im.logout()
        except Exception:  # noqa: BLE001
            pass
    return cuenta


def orden_repasar_rebotes():
    """Relee TODOS los devueltos de la campaña (solo lectura) y aplica la regla del 23/12 a los que ya llegaron.
    Un buzón lleno que se había dado por malo pasa a esperar su reintento, contado desde que rebotó."""
    est = Estado()
    conocidos = set(est.enviados())
    n = {'devueltos': 0, 'no existe': 0, 'lleno': 0, 'lleno que ya no se reintenta': 0, 'bloqueo': 0, 'dudoso': 0, 'de otra lista': 0,
         'nuevas malas': 0, 'pasan a reintento': 0}
    im = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PUERTO, ssl_context=ssl.create_default_context())
    try:
        im.login(REMITE, contrasena_zoho())
        for carpeta in CARPETAS:
            if im.select(f'"{carpeta}"', readonly=True)[0] != 'OK':
                raise CarpetaIlegible(carpeta)
            ok, datos = im.uid('search', None, f'SINCE {dt.date(2026, 12, 9):%d-%b-%Y}')
            if ok != 'OK':
                raise CarpetaIlegible(carpeta)
            for uid in (datos[0] or b'').split():
                _, d = im.uid('fetch', uid.decode(), '(BODY.PEEK[])')
                crudo = next((x[1] for x in d if isinstance(x, tuple)), None)
                if crudo:
                    repasar_uno(est, email.message_from_bytes(crudo, policy=email.policy.default), conocidos, n)
    finally:
        try:
            im.logout()
        except Exception:  # noqa: BLE001
            pass
    est.guardar()
    print('Repaso:', json.dumps(n, ensure_ascii=False))


def repasar_uno(est, msg, conocidos, n):
    if not es_devuelto(msg):
        return
    clase, dest = clasificar(msg, conocidos)       # los avisos de retraso no son devoluciones
    n['devueltos'] += 1
    dest = dest if clase == 'rebote' else []
    if not dest:
        n['de otra lista'] += 1
        return
    tipo = tipo_devuelto(msg)
    n[{'buzon': 'no existe'}.get(tipo, tipo)] += 1
    for q in dest:
        previa = next((s for s in est.supresion if s['email'] == q), None)
        if not previa:
            n['nuevas malas'] += tipo != 'lleno' and est.suprimir(q, MOTIVO_DEVUELTO[tipo])
        if tipo != 'lleno':
            continue
        if previa and (previa['motivo'] not in ('rebote', 'rebote-dudoso', 'bloqueo') or est.veces_enviado(q) != 1):
            n['lleno que ya no se reintenta'] += previa['motivo'] != 'buzon-lleno'
            continue
        cuando = (parsedate_to_datetime(str(msg['Date'])).astimezone(TZ) if msg['Date'] else ahora()).isoformat(timespec='seconds')
        if not previa:
            previa = {'email': q}
            est.supresion.append(previa)
        previa.update(motivo='buzon-lleno', fecha_hora=cuando)
        n['pasan a reintento'] += 1


# ─── Calendario ────────────────────────────────────────────────────────────────────────────

def cupo(dia, control, subida=False):
    """Cupo del día según la escala y lo que pasó el último día de envío; `subida`: el examen fue limpio."""
    if dia.weekday() >= 5 or dia in FESTIVOS or dia in DIAS_SIN_ENVIO or not PRIMER_DIA <= dia <= ULTIMO_DIA:
        return 0
    cupos = control.get('cupos', {})
    if dia.isoformat() in cupos:
        return cupos[dia.isoformat()]
    if dia >= DIA_VUELTA_60:
        return ESCALA[-1]
    if dia >= DIA_EXAMEN:                      # desde el jueves 17: 60, o 100 si el examen fue limpio
        if subida and dia > DIA_EXAMEN:
            return SUBIDA_22 if dia >= DIA_SUBIDA_22 else SUBIDA
        return ESCALA[-1]
    previos = sorted(d for d in cupos if d < dia.isoformat())
    if not previos:
        return ESCALA[0]
    previo = cupos[previos[-1]]
    nivel = ESCALA.index(previo) if previo in ESCALA else len(ESCALA) - 1
    if previos[-1] not in control.get('incidencias', []):
        nivel = min(nivel + 1, len(ESCALA) - 1)
    return ESCALA[nivel]


def ultimo_dia_con_envios(est, antes_de):
    dias = sorted({r['dia'] for r in est.registro
                   if r['resultado'] in ('enviado', 'rechazado') and r['dia'] < antes_de.isoformat()})
    return dt.date.fromisoformat(dias[-1]) if dias else None


def supera_umbral(reb, total, dudosos=0):
    """`reb` son todos los rebotes del día; `dudosos`, los que no se entienden (incluidos en `reb`)."""
    buzon = reb - dudosos
    return (buzon >= MINIMO_BUZON and buzon / max(total, 1) > UMBRAL_BUZON) \
        or dudosos / max(total, MINIMO_DENOMINADOR) > UMBRAL_DUDOSOS


# ─── Órdenes ───────────────────────────────────────────────────────────────────────────────

def parar(est, motivo, resumen='', zoho=False, avisar_correo=True):
    est.control['parado'] = True
    est.control['motivo'] = motivo
    est.control['parado_el'] = ahora().isoformat(timespec='seconds')
    if zoho and est.control.get('cupos'):      # ese día de envío no cuenta para subir de escalón
        est.control.setdefault('incidencias', []).append(max(est.control['cupos']))
    if zoho:                                   # y también el día en que se ve (puede ser antes del primer envío)
        hoy = os.environ.get('CAMPANA_DIA') or ahora().date().isoformat()
        est.control['incidencias'] = sorted(set(est.control.get('incidencias', [])) | {hoy})
        if hoy >= DIA_EXAMEN.isoformat():
            resumen = f'RITMO: NO se sube a {SUBIDA} al día; cuando se reanude, sigue a 60.\n\n{resumen}'
    est.guardar()
    ok = avisar_correo and avisar(
        'PARADA: ' + motivo,
        f'La campaña se ha parado sola.\n\nMotivo: {motivo}\n\n{resumen}\n\n'
        'No se enviará nada más hasta que se reanude a mano (orden «reanudar»).\n'
        'Revisa el buzón de asociaciones@codylife.net.')
    print(f'PARADA: {motivo}')
    # Sin correo posible, el proceso acaba en error y es GitHub quien avisa.
    raise SystemExit(0 if ok else 2)


def autorizado():
    ruta = os.path.join(dir_estado(), 'autorizado')
    return os.path.exists(ruta) and open(ruta, encoding='utf-8').read().strip() == 'si'


def orden_dia(simular=False, maximo=None, enviar=None, dormir=time.sleep, leer=None):
    """`enviar`, `dormir` y `leer` se sustituyen solo en las pruebas (pruebas.py)."""
    enviar = enviar or enviar_uno
    leer = leer or leer_buzon
    est = Estado()
    hoy = dt.date.fromisoformat(os.environ['CAMPANA_DIA']) if os.environ.get('CAMPANA_DIA') else ahora().date()
    if not autorizado():
        print('Campaña NO autorizada (el fichero «autorizado» no dice «si»): no se envía nada.')
        return
    if est.control.get('parado'):
        print(f'Campaña parada desde {est.control.get("parado_el")}: {est.control.get("motivo")}. No se envía nada.')
        return
    def revisar_buzon():
        c = leer(est)
        est.guardar()
        if c.get('zoho'):
            parar(est, 'ha llegado un aviso de Zoho al buzón', resumen_texto(est), zoho=True)
        if c.get('bloqueo'):
            parar(est, 'un correo devuelto por spam o bloqueo', resumen_texto(est), zoho=True)
        return c

    print('Buzón:', json.dumps(revisar_buzon(), ensure_ascii=False))
    objetivo = cupo(hoy, est.control, not est.motivo_para_no_subir())
    falta = max(0, objetivo - est.hechos_hoy(hoy))
    if maximo is not None:
        falta = min(falta, maximo)
    print(f'Día {hoy}: cupo {objetivo}, ya hechos {est.hechos_hoy(hoy)}, a enviar ahora {falta}.')
    previo = ultimo_dia_con_envios(est, hoy)
    if previo:
        reb, tot = est.rebotes_de(previo)
        if supera_umbral(reb, tot, est.dudosos_de(previo)):
            parar(est, f'rebotes del {previo:%d/%m}: {reb} de {tot}', resumen_texto(est))
    if falta == 0:
        return

    pend = est.pendientes()
    if not pend:
        print('No quedan contactos pendientes: la campaña ha terminado.')
        if not est.control.get('fin_avisado'):
            est.control['fin_avisado'] = True
            est.guardar()
            avisar('Campaña terminada', resumen_texto(est))
        return

    est.control.setdefault('cupos', {})[hoy.isoformat()] = objetivo
    if not simular and ahora().time() < HORA_INICIO:  # el cron va en UTC: nunca antes de las 9:00
        espera = (dt.datetime.combine(hoy, HORA_INICIO, TZ) - ahora()).total_seconds()
        if espera > 3600:
            print('Demasiado pronto: no se envía.')
            return
        dormir(max(0, espera))

    inicio = time.monotonic()
    enviados_ahora = rechazos_seguidos = 0
    lote = pend[:falta]
    for i, c in enumerate(lote, 1):
        if not simular and (ahora().time() >= HORA_TOPE or (time.monotonic() - inicio) / 60 > LIMITE_TANDA_MIN):
            print('Fin de tanda por hora o duración: lo sigue la tanda siguiente.')
            break
        if not simular and est.registro:       # entre tandas también se respeta la pausa mínima
            hace = (ahora() - dt.datetime.fromisoformat(est.registro[-1]['fecha_hora'])).total_seconds()
            dormir(max(0, PAUSA[0] - hace))
        try:
            res, det = enviar(c['email'], c['plantilla'])
        except Parada as p:
            parar(est, str(p), resumen_texto(est, hoy), zoho=True)
        est.registro.append({'fecha_hora': ahora().isoformat(timespec='seconds'), 'dia': hoy.isoformat(),
                             'email': c['email'], 'plantilla': c['plantilla'], 'resultado': res, 'detalle': det})
        if res == 'rechazado':
            est.suprimir(c['email'], 'rechazo')
            rechazos_seguidos += 1
            if rechazos_seguidos >= 2:
                parar(est, 'Zoho rechaza destinatarios seguidos (2)', resumen_texto(est, hoy))
        else:
            rechazos_seguidos = 0
            enviados_ahora += 1
        est.guardar()                          # tras CADA envío: un corte no puede provocar repetidos
        if i % CADA_N_BUZON == 0 or i == len(lote):
            revisar_buzon()
            reb, tot = est.rebotes_de(hoy)
            print(f'  {tot} intentados hoy, {reb} rebotes')
            if supera_umbral(reb, tot, est.dudosos_de(hoy)):
                parar(est, f'rebotes de hoy: {reb} de {tot}', resumen_texto(est, hoy))
        if i < len(lote):
            dormir(random.uniform(*PAUSA))
    est.guardar()
    print(f'Tanda terminada: {enviados_ahora} enviados ahora.')
    if est.hechos_hoy(hoy) >= objetivo or not est.pendientes():
        if not simular:
            dormir(PAUSA[0])                   # el resumen también cuenta para el ritmo
        if not avisar(f'Resumen del {hoy:%d/%m}' + titular_subida(est, hoy),
                      '\n'.join(texto_subida(est) + [resumen_texto(est, hoy)])):
            parar(est, 'no se pudo enviar el resumen por Zoho', zoho=True, avisar_correo=False)


def titular_subida(est, dia):
    if dia != DIA_EXAMEN:
        return ''
    return f' · NO sube a {SUBIDA}, se queda en 60' if est.motivo_para_no_subir() else f' · SÍ sube a {SUBIDA} desde mañana'


def texto_subida(est):
    """Lo que Juan pidió saber en el informe: si se ha subido a 100 o no, y por qué."""
    if (est.control.get('cupos') or {}).get(DIA_EXAMEN.isoformat()) is None:
        return []
    no = est.motivo_para_no_subir()
    if no:
        return [f'RITMO: NO se sube a {SUBIDA} al día, se queda en 60. Motivo: {no}.', '']
    return [f'RITMO: SÍ, {SUBIDA} al día desde el viernes 18/12: sin rechazos ni avisos de Zoho. '
            'Si llegara alguno después de este informe, vuelve a 60 y te aviso.', '']


def resumen_texto(est, dia=None):
    motivos = {}
    for s in est.supresion:
        motivos[s['motivo']] = motivos.get(s['motivo'], 0) + 1
    lineas = []
    if dia:
        reb, tot = est.rebotes_de(dia)
        lineas.append(f'Hoy ({dia:%d/%m}): {tot} intentados, {reb} rebotes conocidos por ahora.')
    lineas += [f'Total enviados: {sum(1 for r in est.registro if r["resultado"] == "enviado")} de {len(est.contactos)} contactos.',
               f'Pendientes: {len(est.pendientes())}.',
               f'Rebotes: {sum(motivos.get(m, 0) for m in MOTIVOS_REBOTE)} · Bajas (BAJA): {motivos.get("baja", 0)} · '
               f'Respuestas de personas (dudosas, tratadas como baja): {motivos.get("respuesta", 0)}.',
               f'Respuestas automáticas (no cuentan como baja): {est.control.get("automaticas", 0)}.',
               'Las respuestas de personas pueden ser interés: léelas en el buzón.']
    return '\n'.join(lineas)


def semana_texto(est, hoy):
    """El resumen de los viernes para Juan (23/12): solo va por correo, porque lleva nombres."""
    desde = hoy - dt.timedelta(days=6)
    en_semana = lambda f: desde.isoformat() <= f[:10] <= hoy.isoformat()
    quien = {x['email']: x for x in est.contactos}

    def ficha(correo):
        x = quien.get(correo, {})
        return f"· {x.get('nombre') or '(sin nombre)'} ({x.get('provincia') or 'provincia sin apuntar'}) — {correo}"
    nuevos = [s for s in est.supresion if en_semana(s['fecha_hora'])]
    lista = lambda motivos: [ficha(s['email']) for s in nuevos if s['motivo'] in motivos]
    respuestas, bajas, llenos = lista(('respuesta',)), lista(('baja',)), lista(('buzon-lleno',))
    # Cada asociación tiene un solo correo en la lista: si no sirve, se queda sin contacto.
    sin = lista(tuple(m for m in MOTIVOS_REBOTE if m != 'buzon-lleno'))
    enviados = lambda filas: sum(1 for r in filas if r['resultado'] == 'enviado')
    total_reb = sum(1 for s in est.supresion if s['motivo'] in MOTIVOS_REBOTE)
    bloque = lambda titulo, l: ['', f'{titulo}: {len(l)}'] + (l or ['· ninguna'])
    t = [f'Semana del {desde:%d/%m} al {hoy:%d/%m}', '',
         f"Enviados: {enviados([r for r in est.registro if en_semana(r['dia'])])} (en total, {enviados(est.registro)} de {len(est.contactos)})",
         f'Rebotes: {len(sin) + len(llenos)} (en total, {total_reb})',
         f'Bajas: {len(bajas)}', f'Respuestas de personas: {len(respuestas)}', f'Pendientes: {len(est.pendientes())}',
         'Estado: ' + (f"PARADA ({est.control.get('motivo', '')})" if est.control.get('parado') else 'en marcha')]
    t += bloque('Han respondido', respuestas) + bloque('Han pedido la baja', bajas)
    t += bloque('Se han quedado sin contacto (hay que buscarles otro correo)', sin)
    t += bloque('Buzón lleno (se les vuelve a escribir una vez a los 3 días)', llenos)
    return '\n'.join(t)


def orden_resumen_semanal(leer=None):
    """Cada viernes, también festivo. Lee antes el buzón, y si hay un bloqueo de verdad, para la campaña."""
    est = Estado()
    hoy = dt.date.fromisoformat(os.environ['CAMPANA_DIA']) if os.environ.get('CAMPANA_DIA') else ahora().date()
    if hoy > ULTIMO_DIA + dt.timedelta(days=8):
        print('La campaña acabó hace más de una semana: ya no hay resumen.')
        return
    c = (leer or leer_buzon)(est)
    est.guardar()
    ok = avisar(f'Resumen semanal del {hoy:%d/%m}', semana_texto(est, hoy))
    if (c.get('zoho') or c.get('bloqueo')) and not est.control.get('parado'):
        parar(est, 'aviso de Zoho o correo devuelto por spam o bloqueo', resumen_texto(est), zoho=True)
    if not ok:
        raise SystemExit('No se pudo enviar el resumen semanal.')


def orden_buzon():
    est = Estado()
    c = leer_buzon(est)
    est.guardar()
    print('Buzón:', json.dumps(c, ensure_ascii=False))


def orden_estado():
    est = Estado()
    print('\n'.join(texto_subida(est) + [resumen_texto(est, ahora().date())]))
    print('Autorizada:', autorizado(), '· Parada:', est.control.get('parado'), est.control.get('motivo', ''))
    dias = {}
    for r in est.registro:
        dias.setdefault(r['dia'], {}).setdefault(r['resultado'], 0)
        dias[r['dia']][r['resultado']] += 1
    for d in sorted(dias):
        print(' ', d, dias[d])


def orden_reanudar(leer=None):
    est = Estado()
    c = (leer or leer_buzon)(est)
    if c.get('zoho') or c.get('bloqueo'):      # algo nuevo que nadie ha mirado: primero, la orden «buzon»
        raise SystemExit('Hay un aviso de Zoho o un bloqueo sin revisar: no se reanuda ni se guarda nada.')
    print('Buzón:', json.dumps(c, ensure_ascii=False))
    est.control.update(parado=False, motivo='', reanudado_el=ahora().isoformat(timespec='seconds'))
    est.guardar()
    print('Campaña reanudada.')


def orden_importar(carpeta):
    def n(f):
        return int(re.match(r'DIA(\d+)', f).group(1))
    ficheros = sorted((f for f in os.listdir(carpeta) if re.match(r'DIA\d+.*\.csv$', f)), key=n)
    filas, vistos = [], set()
    for f in ficheros:
        plantilla = 'ninos' if 'ninos' in f.lower() else 'general'
        with open(os.path.join(carpeta, f), encoding='utf-8') as fh:
            for r in csv.DictReader(fh):
                e = r['email'].strip().lower()
                if not RE_CORREO.fullmatch(e) or e in vistos:
                    raise SystemExit(f'{f}: dirección inválida o repetida (fila {len(filas) + 1})')
                vistos.add(e)
                filas.append({'orden': len(filas) + 1, 'email': e, 'nombre': r.get('nombre', ''), 'tema': r.get('tema', ''),
                              'provincia': r.get('provincia', ''), 'plantilla': plantilla, 'fichero': f})
    escribir_csv('contactos', filas, C_CONTACTOS)
    por = {}
    for r in filas:
        por[r['fichero']] = por.get(r['fichero'], 0) + 1
    print(f'{len(filas)} contactos cifrados en contactos.csv.enc:', por)


def orden_prueba(plantilla, destinos):
    for d in destinos:
        res, det = enviar_uno(d, plantilla)
        print(f'destino {destinos.index(d) + 1}: {res} {det}')
        time.sleep(3)


def orden_prueba_avisos():
    """UN correo de prueba (el general) a CAMPANA_AVISOS_A y lectura del buzón. Nunca a asociaciones."""
    destino = os.environ.get('CAMPANA_AVISOS_A', '').strip()
    if not destino:
        raise SystemExit('Falta CAMPANA_AVISOS_A: no se envía nada.')
    try:
        res, det = enviar_uno(destino, 'general')
    except Parada as p:
        raise SystemExit(f'ENVÍO FALLIDO: {p}')
    print(f'Correo de prueba a CAMPANA_AVISOS_A: {res} {det}'.strip())
    if res != 'enviado':
        raise SystemExit(1)
    est = Estado()
    c = leer_buzon(est)
    est.guardar()
    print('Buzón leído por IMAP:', json.dumps(c, ensure_ascii=False))


def main(a):
    if not a:
        print(__doc__)
        return
    o = a[0]
    if o == 'importar':
        orden_importar(a[1])
    elif o == 'prueba':
        orden_prueba(a[1], a[2:])
    elif o == 'dia':
        orden_dia(maximo=int(a[a.index('--max') + 1]) if '--max' in a else None)
    elif o == 'buzon':
        orden_buzon()
    elif o == 'prueba-avisos':
        orden_prueba_avisos()
    elif o == 'estado':
        orden_estado()
    elif o == 'repasar-rebotes':
        orden_repasar_rebotes()
    elif o == 'resumen-semanal':
        orden_resumen_semanal()
    elif o == 'reanudar':
        orden_reanudar()
    else:
        raise SystemExit(f'Orden desconocida: {o}')


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        # En los logs nunca el mensaje de una excepción (puede llevar direcciones): solo el tipo.
        print(f'ERROR {type(e).__name__}' + ('' if EN_ACTIONS else f': {e}'))
        if EN_ACTIONS:
            avisar('ERROR en la campaña', f'El proceso ha fallado con {type(e).__name__}. Mira el log de Actions.')
        raise SystemExit(1)
