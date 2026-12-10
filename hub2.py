# HUB 2 - Garra
# Ao ligar, sobe a garra e segura nessa posicao.
# SINAL_VERDE -> desce a garra, abre (motor A) e responde GARRA_ABERTA
# FECHAR      -> fecha a garra, sobe a garra e responde OBJETO
from hub import port, light_matrix, light
import runloop
import motor
import color

from spikecomm import Central

# =========================
# CONFIGURACAO DA GARRA (edite aqui)
# =========================
# Motor que sobe/desce a garra
GARRA_PORTA = port.E
GARRA_VELOCIDADE = 150            # graus/s para DESCER. Positivo = descer; use -150 para inverter
SUBIR_VELOCIDADE = 500            # graus/s para SUBIR (mais alto = mais forca)
GARRA_TEMPO_MS = 1000             # tempo DESCENDO, em milissegundos
SUBIR_TEMPO_MS = 1500             # tempo SUBINDO

# Motor que abre/fecha a garra
ABRIR_PORTA = port.A
ABRIR_VELOCIDADE = 150            # graus/s. Positivo = abrir; use -150 para inverter
ABRIR_TEMPO_MS = 300              # tempo abrindo
FECHAR_TEMPO_MS = 500             # tempo fechando
FECHAR_SEGURAR_VELOCIDADE = 20    # forca constante segurando o objeto

ESPERA_HUB1_MS = 30000            # tempo maximo esperando o Hub 1 mandar FECHAR

central = Central("HubA", verbose=True)

segurando_objeto = False
sinal_recebido = False


def receber(msg):
    global sinal_recebido
    print("Hub 2 recebeu:", msg)
    if msg == "SINAL_VERDE":
        sinal_recebido = True


central.listen(receber)


async def descer_garra():
    motor.run(GARRA_PORTA, GARRA_VELOCIDADE)
    await runloop.sleep_ms(GARRA_TEMPO_MS)
    motor.stop(GARRA_PORTA)


async def subir_garra():
    # Sobe com forca por um tempo, depois para e segura (HOLD)
    tempo = 0
    while tempo < SUBIR_TEMPO_MS:
        motor.run(GARRA_PORTA, -SUBIR_VELOCIDADE)
        if segurando_objeto:
            motor.run(ABRIR_PORTA, -FECHAR_SEGURAR_VELOCIDADE)
        await runloop.sleep_ms(50)
        tempo += 50
    motor.stop(GARRA_PORTA, stop=motor.HOLD)


async def abrir_garra():
    motor.run(ABRIR_PORTA, ABRIR_VELOCIDADE)
    await runloop.sleep_ms(ABRIR_TEMPO_MS)
    motor.stop(ABRIR_PORTA)


async def fechar_garra():
    motor.run(ABRIR_PORTA, -ABRIR_VELOCIDADE)
    await runloop.sleep_ms(FECHAR_TEMPO_MS)
    # continua apertando devagar para nao soltar o objeto
    motor.run(ABRIR_PORTA, -FECHAR_SEGURAR_VELOCIDADE)


async def pegar_objeto():
    global segurando_objeto

    segurando_objeto = False
    light_matrix.write("V")
    light.color(light.POWER, color.GREEN)

    # 1) Desce e abre a garra
    await descer_garra()
    await abrir_garra()
    central.send("GARRA_ABERTA")
    print("GARRA_ABERTA enviado")

    # 2) Espera o Hub 1 chegar no objeto
    msg = central.wait_for("FECHAR", timeout=ESPERA_HUB1_MS)
    if msg is None:
        print("Hub 1 nao mandou FECHAR, cancelando")
        await subir_garra()
        return

    # 3) Fecha, sobe e avisa que acabou
    await fechar_garra()
    segurando_objeto = True
    await subir_garra()
    central.send("OBJETO")
    print("OBJETO enviado")

    light_matrix.write("-")
    light.color(light.POWER, color.WHITE)


async def main():
    global sinal_recebido

    light_matrix.write("...")
    await subir_garra()

    # Tenta conectar ate conseguir (Hub 1 precisa estar ligado e anunciando)
    while not central.is_connected:
        print("Procurando Hub 1...")
        central.connect()
        await runloop.sleep_ms(500)

    print("Hub 1 conectado!")
    light_matrix.write("-")

    while True:
        # Aperta o objeto a cada loop (forca constante)
        if segurando_objeto:
            motor.run(ABRIR_PORTA, -FECHAR_SEGURAR_VELOCIDADE)

        if sinal_recebido:
            sinal_recebido = False
            await pegar_objeto()

        # Se a conexao cair, reconecta
        if not central.is_connected:
            light_matrix.write("...")
            central.connect()

        await runloop.sleep_ms(50)


runloop.run(main())