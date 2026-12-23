#!/usr/bin/env python3
"""Pruebas de campana.py sin red y con contactos ficticios (@example.org).

    python3 pruebas.py

Comprueban lo que la campaña promete, desde el uso: el cupo de cada día, que nunca se repite
un destinatario, que se para con los rebotes y con los rechazos de Zoho, y cómo se lee el buzón.
"""
import datetime as dt
import email
import email.policy
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import campana as C  # noqa: E402

# Mismo cifrado con menos vueltas: con las 200.000 de verdad la batería tardaba 14 minutos.
C.OPENSSL = [('1000' if x == '200000' else x) for x in C.OPENSSL]

N_CONTACTOS = 600


def msg(crudo):
    return email.message_from_string(crudo.strip() + '\n', policy=email.policy.default)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ['CAMPANA_ESTADO'] = self.tmp.name
        os.environ['CAMPANA_CLAVE'] = 'clave-de-prueba-no-es-la-real'
        os.environ.pop('CAMPANA_GIT_PUSH', None)
        os.environ.pop('CAMPANA_AVISOS_A', None)
        filas = [{'orden': i, 'email': f'asoc{i}@example.org', 'nombre': '', 'tema': '', 'provincia': '',
                  'plantilla': 'ninos' if i % 7 == 0 else 'general', 'fichero': 'x'} for i in range(1, N_CONTACTOS + 1)]
        C.escribir_csv('contactos', filas, C.C_CONTACTOS)
        self.enviados = []
        self.avisos = []
        self._avisar = C.avisar
        self.cuerpos = []
        C.avisar = lambda a, c: self.avisos.append(a) or self.cuerpos.append(c) or True

    def tearDown(self):
        C.avisar = self._avisar
        os.environ.pop('CAMPANA_DIA', None)
        self.tmp.cleanup()

    def autorizar(self, valor='si'):
        with open(os.path.join(self.tmp.name, 'autorizado'), 'w') as f:
            f.write(valor + '\n')

    def enviar(self, destino, plantilla):
        self.enviados.append((destino, plantilla))
        return 'enviado', ''

    def dia(self, fecha, enviar=None, leer=None):
        os.environ['CAMPANA_DIA'] = fecha
        try:
            C.orden_dia(simular=True, enviar=enviar or self.enviar, dormir=lambda s: None,
                        leer=leer or (lambda est: {}))
        except SystemExit:
            pass


class Calendario(Base):
    def test_sin_autorizacion_no_sale_nada(self):
        self.dia('2026-12-14')                  # sin fichero «autorizado»
        for valor in ('no', 'sí', 'SI', ''):    # solo «si» exacto autoriza
            self.autorizar(valor)
            self.dia('2026-12-14')
        self.assertEqual(self.enviados, [])
        self.autorizar('si')
        self.dia('2026-12-14')
        self.assertEqual(len(self.enviados), 30)

    def test_la_escala_sube_si_no_hay_incidencias(self):
        self.autorizar()
        for fecha, n in {'2026-12-11': 0, '2026-12-12': 0, '2026-12-14': 30, '2026-12-15': 0, '2026-12-16': 0,
                         '2026-12-17': 60, '2026-12-18': 100, '2026-12-19': 0, '2026-12-20': 0, '2026-12-21': 100,
                         '2026-12-24': 0, '2026-12-25': 0, '2026-12-28': 60, '2026-12-31': 0, '2027-01-01': 0,
                         '2027-01-04': 60, '2027-01-06': 0, '2027-01-08': 0}.items():
            antes = len(self.enviados)
            self.dia(fecha)
            self.assertEqual(len(self.enviados) - antes, n, fecha)

    def test_todos_los_dias_desde_las_9(self):
        self.assertEqual(C.HORA_INICIO, dt.time(9, 0))

    def test_tras_un_rechazo_de_zoho_no_sube(self):
        self.autorizar()
        def rechaza(d, p):
            raise C.Parada('Zoho rechaza el envío (550)')
        self.dia('2026-12-14', enviar=rechaza)
        C.orden_reanudar(leer=lambda e: {})
        antes = len(self.enviados)
        self.dia('2026-12-17')
        self.assertEqual(len(self.enviados) - antes, 60, 'el jueves 17 son 60')
        self.assertEqual(C.cupo(dt.date(2026, 12, 15), {'cupos': {'2026-12-14': 30}}), 0)

    def test_aviso_de_zoho_de_la_noche_para_y_no_sube(self):
        self.autorizar()
        self.dia('2026-12-14')
        self.enviados.clear()
        self.dia('2026-12-21', leer=lambda e: {'zoho': 1})
        self.assertEqual(self.enviados, [])
        self.assertTrue(C.Estado().control['parado'])
        C.orden_reanudar(leer=lambda e: {})
        self.dia('2026-12-22')
        self.assertEqual(len(self.enviados), 60, 'sigue en 60, no sube a 100')

    def test_si_el_resumen_no_sale_se_para(self):
        self.autorizar()
        C.avisar = lambda a, c: False
        self.dia('2026-12-14')
        self.assertTrue(C.Estado().control['parado'])

    def test_el_ritmo_no_pasa_de_15_por_hora(self):
        self.assertGreaterEqual(C.PAUSA[0], 240)

    def test_repetir_el_dia_no_reenvia_y_completa_el_cupo(self):
        self.autorizar()
        os.environ['CAMPANA_DIA'] = '2026-12-14'
        C.orden_dia(simular=True, maximo=10, enviar=self.enviar, dormir=lambda s: None, leer=lambda e: {})
        self.dia('2026-12-14')          # segunda tanda del mismo día
        self.dia('2026-12-14')          # tercera: ya no queda cupo
        self.assertEqual(len(self.enviados), 30)
        self.assertEqual(len({d for d, _ in self.enviados}), 30)

    def test_orden_y_plantilla_y_un_solo_destinatario(self):
        self.autorizar()
        self.dia('2026-12-14')
        self.assertEqual([d for d, _ in self.enviados], [f'asoc{i}@example.org' for i in range(1, 31)])
        self.assertEqual(self.enviados[6][1], 'ninos')
        self.assertEqual(self.enviados[0][1], 'general')

    def test_suprimidos_no_reciben_nada(self):
        self.autorizar()
        est = C.Estado()
        est.suprimir('asoc1@example.org', 'baja')
        est.suprimir('asoc2@example.org', 'rebote')
        est.guardar()
        self.dia('2026-12-14')
        destinos = [d for d, _ in self.enviados]
        self.assertNotIn('asoc1@example.org', destinos)
        self.assertNotIn('asoc2@example.org', destinos)
        self.assertEqual(len(destinos), 30)

    def test_fuera_de_plazo_del_cupon_no_envia(self):
        self.autorizar()
        self.dia('2027-01-08')
        self.dia('2026-12-25')
        self.dia('2026-12-11')
        self.assertEqual(self.enviados, [])


class Subida(Base):
    """Juan, 16/12/2026: 100 al día desde el viernes 18 solo si el jueves 17 no hubo rechazo ni aviso de Zoho."""

    def setUp(self):
        super().setUp()
        self.autorizar()
        est = C.Estado()
        est.control['cupos'] = {'2026-12-14': 30}
        est.guardar()

    def cuantos(self, dia, **k):
        n = len(self.enviados)
        self.dia(dia, **k)
        return len(self.enviados) - n

    def reanuda(self):
        C.orden_reanudar(leer=lambda e: {})

    def test_jueves_limpio_sube_y_el_informe_lo_dice(self):
        self.assertEqual(self.cuantos('2026-12-17'), 60)
        self.assertEqual(self.avisos, ['Resumen del 17/12 · SÍ sube a 100 desde mañana'])
        self.assertIn('RITMO: SÍ, 100 al día', self.cuerpos[0])
        self.assertEqual([self.cuantos(d) for d in ('2026-12-18', '2026-12-19', '2026-12-21')], [100, 0, 100])

    def test_aviso_de_zoho_el_jueves_se_queda_en_60(self):
        self.cuantos('2026-12-17', leer=lambda e: {'zoho': 1 if self.enviados else 0})
        self.assertIn('RITMO: NO se sube a 100', self.cuerpos[-1])
        self.reanuda()
        self.cuantos('2026-12-17')                     # completa el jueves
        self.assertIn('NO sube a 100', self.avisos[-1])
        self.assertEqual([self.cuantos(d) for d in ('2026-12-18', '2026-12-21', '2026-12-22')], [60, 60, 60])

    def test_aviso_de_zoho_antes_del_primer_envio_del_jueves(self):
        self.assertEqual(self.cuantos('2026-12-17', leer=lambda e: {'zoho': 1}), 0)
        self.reanuda()
        self.assertEqual(self.cuantos('2026-12-17'), 60)
        self.assertIn('NO sube a 100', self.avisos[-1])
        self.assertEqual(self.cuantos('2026-12-18'), 60)

    def test_un_solo_destinatario_rechazado_el_jueves_se_queda_en_60(self):
        def enviar(d, p):
            self.enviar(d, p)
            return ('rechazado', 'x') if len(self.enviados) == 7 else ('enviado', '')
        self.cuantos('2026-12-17', enviar=enviar)
        self.assertIn('NO sube a 100', self.avisos[-1])
        self.assertIn('Zoho rechazó 1', self.cuerpos[-1])
        self.assertEqual(self.cuantos('2026-12-18'), 60)

    def test_aviso_que_llega_la_noche_del_jueves(self):
        self.cuantos('2026-12-17')
        self.assertEqual(self.cuantos('2026-12-18', leer=lambda e: {'bloqueo': 1}), 0)
        self.assertIn('RITMO: NO se sube a 100', self.cuerpos[-1])
        self.reanuda()
        self.assertEqual(self.cuantos('2026-12-18'), 60)

    def test_si_el_jueves_no_se_envia_no_sube(self):
        self.assertEqual(self.cuantos('2026-12-18'), 60)

    def test_un_buzon_inexistente_no_es_rechazo_de_zoho(self):
        def leer(est):
            if self.enviados:
                est.suprimir(self.enviados[0][0], 'rebote')
            return {}
        self.cuantos('2026-12-17', leer=leer)
        self.assertEqual(self.cuantos('2026-12-18'), 100)


class Paradas(Base):
    def test_cuatro_buzones_inexistentes_y_mas_del_10_por_ciento_paran(self):
        self.autorizar()

        def leer(est):   # a los 5 envíos, 4 rebotes
            for d, _ in self.enviados[:4]:
                est.suprimir(d, 'rebote')
            return {}
        self.dia('2026-12-14', leer=leer)
        self.assertEqual(len(self.enviados), 5)
        self.assertTrue(C.Estado().control['parado'])
        self.assertTrue(any('PARADA' in a for a in self.avisos))
        self.enviados.clear()
        self.dia('2026-12-21')
        self.assertEqual(self.enviados, [], 'parada = no se envía nada al día siguiente')

    def test_un_rebote_con_pocos_envios_no_para(self):
        self.autorizar()

        def leer(est):
            if self.enviados:
                est.suprimir(self.enviados[0][0], 'rebote')
            return {}
        self.dia('2026-12-14', leer=leer)          # 1 de 30 = 3 %, no pasa del 5 %
        self.assertEqual(len(self.enviados), 30)
        self.assertFalse(C.Estado().control['parado'])

    def test_rebotes_que_llegan_tarde_paran_al_dia_siguiente(self):
        self.autorizar()
        self.dia('2026-12-14')                      # 30 enviados sin rebotes a la vista
        hechos = [d for d, _ in self.enviados]
        self.enviados.clear()

        def leer(est):                              # por la noche rebotan 4 de 30 = 13 %
            for d in hechos[:4]:
                est.suprimir(d, 'rebote')
            return {}
        self.dia('2026-12-21', leer=leer)
        self.assertEqual(self.enviados, [])
        self.assertTrue(C.Estado().control['parado'])

    def test_zoho_rechaza_el_inicio_de_sesion(self):
        self.autorizar()

        def enviar(d, p):
            if len(self.enviados) == 3:
                raise C.Parada('Zoho rechaza el inicio de sesión (535)')
            return self.enviar(d, p)
        self.dia('2026-12-14', enviar=enviar)
        self.assertEqual(len(self.enviados), 3)
        est = C.Estado()
        self.assertTrue(est.control['parado'])
        self.assertEqual(len([r for r in est.registro if r['resultado'] == 'enviado']), 3,
                         'el registro guarda lo enviado antes de la parada')

    def test_dos_destinatarios_rechazados_seguidos_paran(self):
        self.autorizar()

        def enviar(d, p):
            self.enviados.append((d, p))
            return ('rechazado', '550') if len(self.enviados) in (4, 5) else ('enviado', '')
        self.dia('2026-12-14', enviar=enviar)
        self.assertEqual(len(self.enviados), 5)
        self.assertTrue(C.Estado().control['parado'])

    def test_reanudar(self):
        self.autorizar()
        est = C.Estado()
        est.control['parado'] = True
        est.guardar()
        self.dia('2026-12-14')
        self.assertEqual(self.enviados, [])
        C.orden_reanudar(leer=lambda e: {})
        self.dia('2026-12-14')
        self.assertEqual(len(self.enviados), 30)


CONOCIDOS = {'info@asocia.example.org', 'otra@example.org'}


class Buzon(unittest.TestCase):
    def test_dsn_fallido_es_rebote(self):
        m = msg('''From: Mail Delivery Subsystem <mailer-daemon@zoho.eu>
Subject: Undelivered Mail Returned to Sender
Content-Type: multipart/report; report-type=delivery-status; boundary="b"
MIME-Version: 1.0

--b
Content-Type: text/plain

No se pudo entregar.
--b
Content-Type: message/delivery-status

Reporting-MTA: dns; mx.zoho.eu

Final-Recipient: rfc822; info@asocia.example.org
Action: failed
Status: 5.1.1
--b--''')
        self.assertEqual(C.clasificar(m, CONOCIDOS), ('rebote', ['info@asocia.example.org']))

    def test_dsn_retrasado_no_es_rebote(self):
        m = msg('''From: mailer-daemon@zoho.eu
Subject: Delivery Status Notification (Delay)
Content-Type: multipart/report; report-type=delivery-status; boundary="b"
MIME-Version: 1.0

--b
Content-Type: message/delivery-status

Reporting-MTA: dns; mx.zoho.eu

Final-Recipient: rfc822; info@asocia.example.org
Action: delayed
--b--''')
        self.assertEqual(C.clasificar(m, CONOCIDOS)[0], 'otro')

    def test_rebote_sin_formato_menciona_la_direccion(self):
        m = msg('''From: postmaster@asocia.example.org
Subject: Mensaje no entregado

El buzón info@asocia.example.org no existe.''')
        self.assertEqual(C.clasificar(m, CONOCIDOS), ('rebote', ['info@asocia.example.org']))

    def test_rebote_de_una_direccion_que_no_es_nuestra_no_cuenta(self):
        m = msg('''From: mailer-daemon@zoho.eu
Subject: Undelivered Mail

desconocido@example.com''')
        self.assertEqual(C.clasificar(m, CONOCIDOS), ('otro', []))

    def test_fuera_de_oficina_no_es_baja(self):
        m = msg('''From: info@asocia.example.org
Subject: Respuesta automática: ¿Llevan vuestros socios identificación de emergencia?
Auto-Submitted: auto-replied

Estoy de vacaciones. Si quieres darte de baja escribe BAJA.''')
        self.assertEqual(C.clasificar(m, CONOCIDOS)[0], 'automatica')

    def test_fuera_de_oficina_solo_por_asunto(self):
        m = msg('''From: info@asocia.example.org
Subject: Fuera de la oficina

Vuelvo el lunes.''')
        self.assertEqual(C.clasificar(m, CONOCIDOS)[0], 'automatica')

    def test_aviso_de_zoho(self):
        for de, asunto in (('noreply@zohoaccounts.eu', 'Your account has been blocked'),
                           ('mailer-daemon@mail.zoho.eu', 'Outgoing mail rate exceeded')):
            m = msg(f'From: {de}\nSubject: {asunto}\n\ninfo@asocia.example.org')
            self.assertEqual(C.clasificar(m, CONOCIDOS), ('zoho', []))

    def test_avisos_de_seguridad_de_la_cuenta_no_paran(self):
        for asunto in ('Se ha agregado una nueva dirección de correo electrónico a su cuenta',
                       'Se ha generado una contraseña de aplicación', 'New app-specific password generated',
                       'MFA activada en su cuenta', 'Autenticación de dos factores activada'):
            m = msg(f'From: Zoho <noreply@zohoaccounts.eu>\nSubject: {asunto}\n\n'
                    'Si no ha sido usted, cambie la contraseña de su cuenta.')
            self.assertEqual(C.clasificar(m, CONOCIDOS), ('otro', []), asunto)

    def test_accesos_solo_se_ignoran_desde_github(self):
        asunto = 'Your account asociaciones@codylife.net was recently accessed via IMAP'
        gh, fuera = '172.202.76.65', '88.0.0.1'
        vivo = C.redes_github_en_vivo
        C.redes_github_en_vivo = lambda: []
        try:
            for a, cuerpo, espera in (
                    (asunto, f'IP address: {gh}\nLocation: Iowa, US\nTime: 15 Dec 2026 18:01:05', 'otro'),
                    (asunto, f'<b>IP</b>({gh}).', 'otro'),
                    (asunto, f'IP address: {fuera}', 'zoho'),
                    (asunto, f'{gh} y {fuera}', 'zoho'),
                    (asunto, f'{gh} y 2a0c:5a80:1:2::9', 'zoho'),
                    (asunto, 'Sin ninguna IP', 'zoho'),
                    (asunto, f'{gh}. Your account has been blocked.', 'zoho'),
                    ('Suspicious: account accessed via IMAP', gh, 'zoho'),
                    ('New sign-in to your Zoho account', gh, 'otro'),
                    ('Nuevo inicio de sesión en su cuenta', gh, 'otro'),
                    ('New sign-in to your Zoho account', fuera, 'zoho'),
                    ('Nuevo inicio de sesión en su cuenta', fuera, 'zoho'),
                    ('Nuevo inicio de sesión en su cuenta', 'sin IP', 'zoho'),
                    ('Intento de inicio de sesión sospechoso', gh, 'zoho')):
                m = msg(f'From: Zoho <noreply@zohoaccounts.eu>\nSubject: {a}\n\n{cuerpo}')
                self.assertEqual(C.clasificar(m, CONOCIDOS), (espera, []), (a, cuerpo))
            # Una red nueva de GitHub que aún no está en la lista guardada.
            C.redes_github_en_vivo = lambda: ['88.0.0.0/24']
            m = msg(f'From: noreply@zohoaccounts.eu\nSubject: {asunto}\n\n{fuera}')
            self.assertEqual(C.clasificar(m, CONOCIDOS), ('otro', []))
        finally:
            C.redes_github_en_vivo = vivo

    def test_lo_que_no_es_seguridad_clara_sigue_parando(self):
        alias = 'Se ha agregado una nueva dirección de correo electrónico a su cuenta'
        for de, asunto, cuerpo in (
                ('noreply@zoho.eu', 'Su correo saliente está bloqueado', 'x'),
                ('noreply@zohoaccounts.eu', 'Su correo saliente está bloqueado', 'x'),
                ('noreply@zohoaccounts.eu', 'Su cuenta ha sido suspendida', 'x'),
                ('noreply@zohoaccounts.eu', 'Inicio de sesión bloqueado', 'x'),
                ('noreply@zohoaccounts.eu', 'Intento de inicio de sesión sospechoso', 'x'),
                ('noreply@zohoaccounts.eu', 'Ha alcanzado el límite de envío', 'x'),
                ('noreply@zohoaccounts.eu', 'Un asunto que nadie ha visto', 'x'),
                ('noreply@zohoaccounts.eu', alias, 'Su correo saliente está bloqueado.'),
                ('noreply@zohoaccounts.eu', alias, 'Su cuenta ha sido bloqueada.'),
                ('noreply@zoho.eu', alias, 'x')):
            m = msg(f'From: {de}\nSubject: {asunto}\n\n{cuerpo}')
            self.assertEqual(C.clasificar(m, CONOCIDOS), ('zoho', []), (de, asunto, cuerpo))

    def test_baja(self):
        m = msg('''From: Asociación <INFO@asocia.example.org>
Subject: RE: ¿Llevan vuestros socios identificación de emergencia?

baja, gracias''')
        self.assertEqual(C.clasificar(m, CONOCIDOS), ('baja', ['info@asocia.example.org']))

    def test_baja_por_el_asunto_del_mailto(self):
        m = msg('''From: info@asocia.example.org
Subject: BAJA

''')
        self.assertEqual(C.clasificar(m, CONOCIDOS)[0], 'baja')

    def test_la_baja_citada_de_nuestro_pie_no_cuenta_como_baja_pero_si_suprime(self):
        m = msg('''From: info@asocia.example.org
Subject: RE: ¿Llevan vuestros socios identificación de emergencia?

Nos interesa, ¿nos mandáis la imagen?

El lun, 14 dic 2026, Codylife escribió:
> Si preferís no recibir más correos de Codylife, responded con la palabra BAJA''')
        self.assertEqual(C.clasificar(m, CONOCIDOS), ('respuesta', ['info@asocia.example.org']))

    def test_responde_otra_direccion_de_la_asociacion(self):
        m = msg('''From: presidenta@gmail.example
Subject: RE: identificación

No nos interesa.

De: Codylife
Para: otra@example.org''')
        self.assertEqual(C.clasificar(m, CONOCIDOS), ('respuesta', ['otra@example.org']))

    def test_correo_que_no_tiene_que_ver(self):
        m = msg('''From: alguien@example.com
Subject: Factura

Adjunto factura.''')
        self.assertEqual(C.clasificar(m, CONOCIDOS), ('otro', []))


def devuelto(motivo, destino='info@asocia.example.org', de='mailer-daemon@mail.zoho.eu', accion='failed'):
    """Un devuelto como los reales: motivo arriba, informe, y copia de nuestro correo con sus cabeceras."""
    return msg(f'''From: {de}
To: asociaciones@codylife.net
Subject: Undelivered Mail Returned to Sender
MIME-Version: 1.0
Content-Type: multipart/report; report-type=delivery-status; boundary="b"

--b
Content-Type: text/plain; charset=utf-8

A message that you sent could not be delivered. This is a permanent error.
{destino}, ERROR CODE :{motivo}
--b
Content-Type: message/delivery-status

Reporting-MTA: dns; mx.zohomail.eu

Final-Recipient: rfc822; {destino}
Action: {accion}
Diagnostic-Code: {motivo}
--b
Content-Type: message/rfc822

From: asociaciones@codylife.net
To: {destino}
Subject: x
Authentication-Results: spf=pass dkim=pass dmarc=pass policy blocked spam

BAJA
--b--''')


class Freno(Base):
    """Decisión de Juan, 16/12/2026."""

    LLENO = '552 5.2.2 Mailbox is full / Blocks limit exceeded / Inode limit exceeded'
    # El del 23/12: buzón lleno de Hotmail con las cabeceras de nuestro correo pegadas detrás («AntiSpam», «spf»).
    LLENO_365 = ("The recipient's mailbox is full and can't accept messages now. Remote server returned '554 5.2.2 mailbox full; "
                 "QuotaExceededException' Original message headers: X-MS-Exchange-AntiSpam-MessageData-0; spf=pass dkim=pass")
    LLENOS = [LLENO, LLENO_365, '452 4.2.2 The recipient mailbox is over quota']
    BUZON = ['550 - 5.5.0 Requested action not taken: mailbox unavailable (S2017062302). [MI3PEPF00008495.eurprd03.prod.outlook.com]',
             '550 5.1.1 <x@y.example>: Recipient address rejected: User unknown (in reply to RCPT TO command)',
             '550-5.1.1 The email account that you tried to reach does not exist.',
             '550 No such user here (mx1.antispam.example)',
             # Los dos del 22/12 que pararon la campaña sin ser spam:
             '554 5.7.1 <info@asocia.example.org>: Relay access denied (mx.serviciodecorreo.es)',
             '451 4.4.4 Mail received as unauthenticated, incoming to a recipient domain configured in a hosted tenant which has no mail-enabled subscriptions. ATTR5',
             '550-5.1.1 The email account that you tried to reach does not exist. Please try 550-5.1.1 '
             'double-checking the recipient\'s email address for typos or 550-5.1.1 unnecessary spaces. '
             'For more information, go to 550 5.1.1 https://support.google.com/mail/?p=NoSuchUser - gsmtp']
    BLOQUEO = ['554 -  5.1.8 Sender Address Blocked',
               '550 5.7.1 Unfortunately, messages from [136.143.169.17] weren\'t sent. Part of their network is on our block list (S3140).',
               '550-5.7.26 This mail is unauthenticated',
               '550 5.7.1 Our system has detected that this message is likely unsolicited mail',
               '554 5.7.1 Service unavailable; Client host blocked using zen.spamhaus.org',
               '550 Message rejected as spam', '550 rejected due to poor reputation', '550 5.4.6 Unusual sending activity',
               '550 mailbox unavailable: blocked by policy',
               '554 5.7.1 Relay access denied; client host blocked using zen.spamhaus.org',
               '550 5.1.1 User unknown; message rejected as spam', '554 5.7.1 Message refused']
    DUDOSO = ['550 5.0.0 Error', '554 Transaction failed', '550 5.4.1 Recipient address rejected: Access denied']

    def test_que_es_cada_devuelto(self):
        for tipo, casos in (('buzon', self.BUZON), ('lleno', self.LLENOS), ('bloqueo', self.BLOQUEO), ('dudoso', self.DUDOSO)):
            for caso in casos:
                for de in ('mailer-daemon@mail.zoho.eu', 'MAILER-DAEMON@mx.example.com'):
                    with self.subTest(tipo=tipo, caso=caso, de=de):
                        self.assertEqual(C.tipo_devuelto(devuelto(caso, de=de)), tipo)

    def _tratar(self, *mensajes):
        est = C.Estado()
        cuenta = dict.fromkeys(('zoho', 'bloqueo', 'rebote', 'baja', 'respuesta', 'automatica', 'otro', 'nuevos_suprimidos'), 0)
        for m in mensajes:
            C.tratar(est, m, CONOCIDOS, cuenta)
        return est, cuenta

    def test_lleno_o_inexistente_suprime_y_no_es_aviso_de_zoho(self):
        for caso, motivo in [(c, 'rebote') for c in self.BUZON] + [(c, 'buzon-lleno') for c in self.LLENOS]:
            with self.subTest(caso=caso):
                est, c = self._tratar(devuelto(caso))
                self.assertEqual([(s['email'], s['motivo']) for s in est.supresion], [('info@asocia.example.org', motivo)])
                self.assertEqual((c['zoho'], c['bloqueo']), (0, 0))

    def test_todo_bloqueo_devuelto_se_cuenta_para_parar(self):
        for caso in self.BLOQUEO:
            for de in ('mailer-daemon@mail.zoho.eu', 'MAILER-DAEMON@mx.example.com'):
                with self.subTest(caso=caso, de=de):
                    _, c = self._tratar(devuelto(caso, de=de))
                    self.assertGreaterEqual(c['zoho'] + c['bloqueo'], 1)

    def test_bloqueo_de_la_otra_campana_no_para(self):
        """22/12: el buzón es compartido; el «554 5.7.1» de una asociación paró los clubes y al revés."""
        for caso in self.BLOQUEO:
            with self.subTest(caso=caso):
                est, c = self._tratar(devuelto(caso, destino='ajena@otra-campana.example.net'))
                self.assertEqual(c['bloqueo'], 0)
                self.assertEqual(est.supresion, [])

    def test_bloqueo_propio_sigue_parando(self):
        _, c = self._tratar(devuelto('550 Message rejected as spam'))
        self.assertEqual(c['bloqueo'], 1)

    def test_bloqueo_sin_destinatario_conocido_para_por_si_acaso(self):
        m = msg('''From: MAILER-DAEMON@mx.example.com
Subject: Undelivered Mail Returned to Sender

550 Message rejected as spam''')
        self.assertEqual(C.destinatarios_devuelto(m), set())
        _, c = self._tratar(m)
        self.assertEqual(c['bloqueo'], 1)

    def test_devuelto_de_un_reenvio_ajeno_no_suprime_ni_para(self):
        est, c = self._tratar(devuelto(self.BUZON[2], destino='interno@club.example.com', de='MAILER-DAEMON@mo555.mail-out.ovh.net'))
        self.assertEqual(est.supresion, [])
        self.assertEqual((c['zoho'], c['bloqueo'], c['rebote']), (0, 0, 0))

    def test_un_solo_bloqueo_para_y_no_sube_el_cupo(self):
        self.autorizar()
        self.dia('2026-12-14', leer=lambda e: {'bloqueo': 1 if self.enviados else 0})
        self.assertEqual(len(self.enviados), 5)
        est = C.Estado()
        self.assertTrue(est.control['parado'])
        self.assertIn('2026-12-14', est.control['incidencias'])

    def test_no_se_reanuda_con_algo_sin_revisar(self):
        est = C.Estado()
        est.control['parado'] = True
        est.guardar()
        for clave in ('bloqueo', 'zoho'):
            with self.assertRaises(SystemExit):
                C.orden_reanudar(leer=lambda e: {clave: 1})
            self.assertTrue(C.Estado().control['parado'])

    def test_los_bordes_del_umbral(self):
        self.assertFalse(C.supera_umbral(2, 30), 'el caso del 16/12')
        self.assertFalse(C.supera_umbral(3, 5), 'menos de 4 nunca para')
        self.assertFalse(C.supera_umbral(4, 40), '10 % justo no lo supera')
        self.assertTrue(C.supera_umbral(4, 39))
        self.assertFalse(C.supera_umbral(6, 60))
        self.assertTrue(C.supera_umbral(7, 60))
        self.assertFalse(C.supera_umbral(1, 5, 1), 'un dudoso suelto: como antes')
        self.assertTrue(C.supera_umbral(2, 30, 2), 'dos dudosos de 30: como antes')

    def test_dos_dudosos_paran(self):
        self.autorizar()

        def leer(est):
            for d, _ in self.enviados[:2]:
                est.suprimir(d, 'rebote-dudoso')
            return {}
        self.dia('2026-12-14', leer=leer)
        self.assertEqual(len(self.enviados), 5)
        self.assertTrue(C.Estado().control['parado'])


ZOHO_23_12 = """Delivery failed as the recipient server rejected the email. The recipient server rejected the email. The reason for
rejection can include email policies or restrictions, anti-spam policies, and invalid email address or domain. Learn more
about the reasons for email delivery failure. """


class FraseDeRelleno(unittest.TestCase):
    """23/12: la frase genérica de Zoho paró la campaña por un buzón que no existe."""
    def tipo(self, motivo):
        return C.tipo_devuelto(devuelto(ZOHO_23_12 + motivo))

    def test_manda_lo_que_dice_el_servidor(self):
        self.assertEqual(self.tipo('550 5.5.0 Requested action not taken: mailbox unavailable (S2017062302).'), 'buzon')
        self.assertEqual(self.tipo('550 5.1.1 User unknown in virtual mailbox table'), 'buzon')
        self.assertEqual(self.tipo('554 5.2.2 mailbox full'), 'lleno' if hasattr(C, 'RE_D_LLENO') else 'buzon')
        self.assertEqual(self.tipo('421 4.4.1 Host not reachable'), 'dudoso')

    def test_un_bloqueo_de_verdad_sigue_parando(self):
        for motivo in ('550 5.7.1 Message rejected as spam', '550 5.7.1 Unfortunately, messages from [1.2.3.4] were not sent. block list (S3140)',
                       '554 5.7.1 Service unavailable; Client host blocked using Spamhaus', '421 4.7.0 our system has detected an unusual rate of unsolicited mail',
                       '550 5.7.26 unauthenticated sender, DMARC policy', '550 anti-spam policy violation'):
            self.assertEqual(self.tipo(motivo), 'bloqueo', motivo)


class ResumenSemanal(Base):
    def prepara(self, leer):
        est = C.Estado()
        est.registro = [{'fecha_hora': '', 'dia': d, 'email': f'asoc{i}@example.org', 'plantilla': 'general', 'resultado': 'enviado', 'detalle': ''}
                        for i, d in ((1, '2026-12-17'), (2, '2026-12-21'), (3, '2026-12-22'), (4, '2026-12-23'), (5, '2026-12-23'))]
        est.supresion = [{'email': f'asoc{i}@example.org', 'motivo': m, 'fecha_hora': f + 'T10:00:00+01:00'}
                         for i, m, f in ((1, 'rebote', '2026-12-18'), (2, 'respuesta', '2026-12-22'), (3, 'rebote', '2026-12-23'), (4, 'buzon-lleno', '2026-12-23'), (5, 'baja', '2026-12-24'))]
        est.contactos[1]['nombre'], est.contactos[2]['nombre'] = 'La que responde', 'La que no existe'
        C.escribir_csv('contactos', est.contactos, C.C_CONTACTOS)
        est.guardar()
        os.environ['CAMPANA_DIA'] = '2026-12-25'
        C.orden_resumen_semanal(leer=leer)

    def test_cuenta_solo_la_semana_y_dice_quien(self):
        self.prepara(lambda est: {})
        t = self.cuerpos[0]
        for trozo in ('Enviados: 4 (en total, 5 de', 'Rebotes: 2 (en total, 3)', 'Bajas: 1', 'Respuestas de personas: 1',
                      'La que responde', 'asoc2@example.org', 'La que no existe'):
            self.assertIn(trozo, t)
        self.assertNotIn('asoc1@example.org', t)
        self.assertLess(t.index('Se han quedado sin contacto'), t.index('La que no existe'))
        self.assertEqual(self.avisos, ['Resumen semanal del 25/12'])

    def test_si_al_leer_hay_un_bloqueo_para(self):
        with self.assertRaises(SystemExit):
            self.prepara(lambda est: {'bloqueo': 1})
        self.assertTrue(C.Estado().control['parado'])
        self.assertEqual(len(self.avisos), 2)

    def test_acabada_la_campana_se_calla(self):
        os.environ['CAMPANA_DIA'] = '2027-01-22'
        C.orden_resumen_semanal(leer=lambda est: self.fail('no debe leer'))
        self.assertEqual(self.avisos, [])


class ImapFalso:
    """Un buzón con carpetas; guarda qué se ha leído."""
    def __init__(self, carpetas):
        self.c, self.leidos = carpetas, []

    def __call__(self, *a, **k):
        return self

    def login(self, *a):
        pass

    logout = login

    def select(self, nombre, readonly=False):
        assert readonly, 'el buzón solo se abre en lectura'
        self.n = nombre.strip('"')
        return ('OK' if self.n in self.c else 'NO'), [b'']

    def response(self, _):
        return 'UIDVALIDITY', [b'1']

    def uid(self, orden, *a):
        if orden == 'search':
            self.criterio = a[1]
            return 'OK', [' '.join(map(str, self.c[self.n])).encode()]
        self.leidos.append((self.n, int(a[0])))
        return 'OK', [(b'', self.c[self.n][int(a[0])].as_bytes())]


class Carpetas(Base):
    def leer(self, carpetas):
        est = C.Estado()
        est.registro = [{'fecha_hora': '', 'dia': '2026-12-14', 'email': 'info@asocia.example.org', 'plantilla': '',
                         'resultado': 'enviado', 'detalle': ''}]
        falso = ImapFalso(carpetas)
        antes, pw = C.imaplib.IMAP4_SSL, C.contrasena_zoho
        C.imaplib.IMAP4_SSL, C.contrasena_zoho = falso, lambda: 'x'
        try:
            primera = C.leer_buzon(est)
            n = len(falso.leidos)
            C.leer_buzon(est)
            self.assertEqual(len(falso.leidos), n, 'nada se trata dos veces')
        finally:
            C.imaplib.IMAP4_SSL, C.contrasena_zoho = antes, pw
        return est, primera

    def test_ve_un_bloqueo_en_cualquiera_de_las_tres(self):
        for carpeta in ('INBOX', 'Notification', 'Correo no deseado', 'Rebotes'):
            with self.subTest(carpeta=carpeta):
                c = {'INBOX': {}, 'Notification': {}, 'Correo no deseado': {}, 'Rebotes': {}}
                c[carpeta] = {7: devuelto('550 5.7.1 blocked', de='MAILER-DAEMON@mx.example.com')}
                _, cuenta = self.leer(c)
                self.assertEqual(cuenta['bloqueo'], 1)

    def test_cada_carpeta_lleva_su_marca(self):
        est, _ = self.leer({'INBOX': {9: devuelto(Freno.LLENO)}, 'Notification': {2: devuelto(Freno.LLENO)}, 'Correo no deseado': {}, 'Rebotes': {}})
        self.assertEqual(est.control['ultimo_uid'], 9)
        self.assertEqual(est.control['carpetas']['Notification']['ultimo_uid'], 2)

    def test_si_falta_una_carpeta_da_error(self):
        with self.assertRaises(C.CarpetaIlegible):
            self.leer({'INBOX': {}, 'Notification': {}})


class Mensaje(unittest.TestCase):
    def test_cabeceras_y_partes(self):
        for p in ('general', 'ninos'):
            m = C.componer('info@asocia.example.org', p)
            self.assertEqual(m.get_all('To'), ['info@asocia.example.org'])
            self.assertIsNone(m.get('Cc'))
            self.assertIsNone(m.get('Bcc'))
            self.assertEqual(m['From'], 'Codylife <asociaciones@codylife.net>')
            self.assertEqual(m['List-Unsubscribe'], '<mailto:asociaciones@codylife.net?subject=BAJA>')
            tipos = [x.get_content_type() for x in m.walk()]
            self.assertEqual(tipos, ['multipart/alternative', 'text/plain', 'text/html'])
            crudo = m.as_string().lower()
            self.assertNotIn('brevo', crudo)
            for parte in m.iter_parts():
                self.assertIn('BAJA', parte.get_content())
                self.assertIn('NAVIDAD20', parte.get_content())

    def test_cada_plantilla_tiene_sus_fotos(self):
        self.assertIn('ninos-digital-qr-v2.jpg', C.componer('a@example.org', 'ninos').as_string())
        self.assertNotIn('ninos-', C.componer('a@example.org', 'general').as_string())


class Cifrado(Base):
    def test_en_disco_no_hay_direcciones(self):
        for f in os.listdir(self.tmp.name):
            with open(os.path.join(self.tmp.name, f), 'rb') as fh:
                self.assertNotIn(b'example.org', fh.read())


class BuzonLleno(Base):
    """Decisión de Juan (23/12): no existe → nunca más; buzón lleno → un reintento a los 3 días, y si rebota, mala."""
    LLENO = '552 5.2.2 Mailbox is full / Blocks limit exceeded / Inode limit exceeded'
    MUERTA = '550 5.1.1 user unknown'

    def setUp(self):
        super().setUp()
        self.autorizar()
        self._ahora = C.ahora
        self.reloj('2026-12-17')

    def tearDown(self):
        C.ahora = self._ahora
        super().tearDown()

    def reloj(self, dia, hora=12):
        C.ahora = lambda: dt.datetime.combine(dt.date.fromisoformat(dia), dt.time(hora), C.TZ)

    def llega(self, motivo, correo='asoc1@example.org'):
        est = C.Estado()
        cuenta = dict.fromkeys(('zoho', 'bloqueo', 'rebote', 'baja', 'respuesta', 'automatica', 'otro', 'nuevos_suprimidos'), 0)
        C.tratar(est, motivo if not isinstance(motivo, str) else devuelto(motivo, destino=correo), set(est.enviados()), cuenta)
        est.guardar()
        return cuenta

    def motivo(self, correo='asoc1@example.org'):
        return next((s['motivo'] for s in C.Estado().supresion if s['email'] == correo), None)

    def veces(self, correo='asoc1@example.org'):
        return sum(1 for d, _ in self.enviados if d == correo)

    def dias(self, *dd):
        for d in dd:
            self.reloj(d)
            self.dia(d)

    def test_no_existe_nunca_mas(self):
        self.dias('2026-12-17')
        self.llega(self.MUERTA)
        self.dias('2026-12-18', '2026-12-21', '2026-12-22', '2026-12-28')
        self.assertEqual((self.veces(), self.motivo()), (1, 'rebote'))

    def test_lleno_un_solo_reintento_a_los_tres_dias(self):
        self.dias('2026-12-17')
        c = self.llega(self.LLENO)
        self.assertEqual((c['zoho'], c['bloqueo'], self.motivo()), (0, 0, 'buzon-lleno'))
        self.llega(self.LLENO)                          # un segundo aviso del mismo envío no lo condena
        self.assertEqual(self.motivo(), 'buzon-lleno')
        self.dias('2026-12-18')
        self.assertEqual(self.veces(), 1)               # todavía no
        self.dias('2026-12-21', '2026-12-22', '2026-12-28')
        self.assertEqual(self.veces(), 2)               # uno, y solo uno
        self.llega(self.LLENO)
        self.assertEqual(self.motivo(), 'rebote')
        self.dias('2026-12-29', '2026-12-30', '2027-01-04')
        self.assertEqual(self.veces(), 2)

    def test_el_reintento_no_cuenta_como_rebote_antes_de_rebotar(self):
        self.dias('2026-12-17')
        self.llega(self.LLENO)
        self.assertEqual(C.Estado().rebotes_de(dt.date(2026, 12, 17))[0], 1)
        self.dias('2026-12-18', '2026-12-21')
        self.assertEqual(C.Estado().rebotes_de(dt.date(2026, 12, 21))[0], 0)

    def test_una_baja_manda_sobre_el_buzon_lleno(self):
        self.dias('2026-12-17')
        self.llega(self.LLENO)
        self.llega(msg('From: asoc1@example.org\nTo: asociaciones@codylife.net\nSubject: BAJA\n\nBAJA'))
        self.dias('2026-12-21', '2026-12-28')
        self.assertEqual((self.veces(), self.motivo()), (1, 'baja'))

    def test_repaso_de_lo_que_ya_habia_llegado(self):
        self.dias('2026-12-17')
        est = C.Estado()
        for c in ('asoc1@example.org', 'asoc2@example.org', 'asoc3@example.org'):
            est.suprimir(c, 'baja' if c.startswith('asoc3') else 'rebote')   # así los dejaba la regla vieja
        n = dict.fromkeys(('devueltos', 'no existe', 'lleno', 'lleno que ya no se reintenta', 'bloqueo', 'dudoso',
                           'de otra lista', 'nuevas malas', 'pasan a reintento'), 0)
        for motivo, c in ((self.LLENO, 1), (self.MUERTA, 2), (self.LLENO, 3), (self.MUERTA, 4), (self.LLENO, 9999)):
            C.repasar_uno(est, devuelto(motivo, destino=f'asoc{c}@example.org'), set(est.enviados()), n)
        est.guardar()
        self.assertEqual([self.motivo(f'asoc{i}@example.org') for i in (1, 2, 3, 4)], ['buzon-lleno', 'rebote', 'baja', 'rebote'])
        self.assertEqual((n['pasan a reintento'], n['nuevas malas'], n['de otra lista']), (1, 1, 1))


class Textos(unittest.TestCase):
    def test_siempre_identificador_nunca_pulsera(self):
        for f in ('correo-general.html', 'correo-general.txt', 'correo-ninos.html', 'correo-ninos.txt'):
            t = open(os.path.join(C.AQUI, f), encoding='utf-8').read().lower()
            for palabra in ('pulsera', 'pulseira', 'brazalete'):
                self.assertNotIn(palabra, t, f)


if __name__ == '__main__':
    unittest.main(verbosity=1)
