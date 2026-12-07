# HUB 2 - Conecta no Hub 1 e, ao receber SINAL_VERDE,
# desce a garra (motor na porta E).
from hub import port, light_matrix, light
import runloop
import motor
import color

from spikecomm import Central

# =========================
# CONFIGURACAO DA GARRA (edite aqui)
# =========================
GARRA_PORTA = port.E
GARRA_VELOCIDADE = 300     # graus/s. Use -300 para inverter o sentido
GARRA_TEMPO_MS = 1000      # tempo girando, em milissegundos
DESCER_SO_UMA_VEZ = False  # True: desce so no primeiro sinal; False: desce a cada sinal

central = Central("HubA", verbose=True)

# O callback so levanta uma flag; a acao roda no loop principal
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


async def main():
    global sinal_recebido

    garra_abaixada = False
    light_matrix.write("...")

    # Tenta conectar ate conseguir (Hub 1 precisa estar ligado e anunciando)
    while not central.is_connected:
        print("Procurando Hub 1...")
        central.connect()
        await runloop.sleep_ms(500)

    print("Hub 1 conectado!")
    light_matrix.write("OK")
    await runloop.sleep_ms(1000)
    light_matrix.write("-")

    while True:
        if sinal_recebido:
            sinal_recebido = False

            if DESCER_SO_UMA_VEZ and garra_abaixada:
                print("Garra ja foi abaixada, ignorando sinal")
            else:
                light_matrix.write("V")
                light.color(light.POWER, color.GREEN)
                await descer_garra()
                garra_abaixada = True
                light_matrix.write("-")
                light.color(light.POWER, color.WHITE)

        # Se a conexao cair, reconecta
        if not central.is_connected:
            light_matrix.write("...")
            central.connect()

        await runloop.sleep_ms(50)


runloop.run(main())