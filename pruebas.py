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

N_CONTACTOS = 400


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
        C.avisar = lambda a, c: self.avisos.append(a) or True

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
        for fecha, n in {'2026-12-11': 0, '2026-12-12': 0, '2026-12-14': 30,
                         '2026-12-15': 0, '2026-12-16': 0, '2026-12-17': 0, '2026-12-18': 0,
                         '2026-12-19': 0, '2026-12-21': 60, '2026-12-22': 100,
                         '2026-12-23': 150}.items():
            antes = len(self.enviados)
            self.dia(fecha)
            self.assertEqual(len(self.enviados) - antes, n, fecha)

    def test_el_lunes_21_no_empieza_hasta_las_11(self):
        self.assertEqual(C.hora_inicio(dt.date(2026, 12, 21)), dt.time(11, 0))
        self.assertEqual(C.hora_inicio(dt.date(2026, 12, 22)), dt.time(9, 0))

    def test_tras_un_rechazo_de_zoho_no_sube(self):
        self.autorizar()
        self.dia('2026-12-14')

        def rechaza(d, p):
            raise C.Parada('Zoho rechaza el envío (550)')
        self.dia('2026-12-21', enviar=rechaza)
        C.orden_reanudar(leer=lambda e: {})
        antes = len(self.enviados)
        self.dia('2026-12-22')
        self.assertEqual(len(self.enviados) - antes, 60, 'se queda en la cifra del día anterior')

    def test_aviso_de_zoho_de_la_noche_para_y_no_sube(self):
        self.autorizar()
        self.dia('2026-12-14')
        self.enviados.clear()
        self.dia('2026-12-21', leer=lambda e: {'zoho': 1})
        self.assertEqual(self.enviados, [])
        self.assertTrue(C.Estado().control['parado'])
        C.orden_reanudar(leer=lambda e: {})
        self.dia('2026-12-22')
        self.assertEqual(len(self.enviados), 30)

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


class Paradas(Base):
    def test_rebotes_de_hoy_por_encima_del_5_por_ciento_paran(self):
        self.autorizar()

        def leer(est):   # a los 10 envíos llegan 2 rebotes: 2/20 = 10 % > 5 %
            for d, _ in self.enviados[:2]:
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

        def leer(est):                              # por la noche rebotan 3 de 30 = 10 %
            for d in hechos[:3]:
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


if __name__ == '__main__':
    unittest.main(verbosity=1)
