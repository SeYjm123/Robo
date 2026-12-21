# HUB 2 - Garra
# Botao ESQUERDO inicia (do zero) | Botao DIREITO para
# Ao iniciar: sobe a garra ate o batente (sem peso) e SALVA essa posicao como TOPO (0).
# SINAL_VERDE -> desce a garra, abre e responde GARRA_ABERTA
# FECHAR      -> fecha a garra, sobe ate o TOPO e responde OBJETO
from hub import port, light_matrix, light, button
import runloop
import motor
import color

from spikecomm import Central

# =========================
# CONFIGURACAO DA GARRA
# =========================
GARRA_PORTA = port.E
GARRA_VELOCIDADE = 150
GARRA_TEMPO_MS = 1000

CALIBRAR_VELOCIDADE = 300
CALIBRAR_TIMEOUT_MS = 5000
CALIBRAR_PARADO_MS = 400
CALIBRAR_MOVIMENTO_MIN = 3

TOPO = 0
TOPO_TOLERANCIA = 8
SUBIR_VELOCIDADE_MAX = 500
SUBIR_VELOCIDADE_MIN = 80
SUBIR_GANHO = 5
SUBIR_TIMEOUT_MS = 4000

ABRIR_PORTA = port.A
ABRIR_VELOCIDADE = 150
ABRIR_TEMPO_MS = 300
FECHAR_TEMPO_MS = 500
FECHAR_SEGURAR_VELOCIDADE = 20

ESPERA_HUB1_MS = 30000

# posicao do motor da garra quando o programa foi carregado
ABRIR_INICIAL = motor.relative_position(ABRIR_PORTA)

rodando = False
segurando_objeto = False
mensagens = []   # mensagens recebidas do Hub 1

central = Central("HubA", verbose=True)


def receber(msg):
    print("Hub 2 recebeu:", msg)
    mensagens.append(msg)


central.listen(receber)


# True se o botao direito foi apertado
def parou():
    global rodando
    if button.pressed(button.RIGHT):
        rodando = False
    return not rodando


# Pausa que pode ser interrompida (devolve False se parou)
async def esperar(ms):
    tempo = 0
    while tempo < ms:
        if parou():
            return False
        await runloop.sleep_ms(20)
        tempo += 20
    return not parou()


async def esperar_mensagem(esperada, timeout):
    tempo = 0
    while tempo < timeout and not parou():
        if esperada in mensagens:
            mensagens.remove(esperada)
            return True
        await runloop.sleep_ms(20)
        tempo += 20
    return False


def erro_topo():
    return motor.relative_position(GARRA_PORTA) - TOPO


def apertar_objeto():
    if segurando_objeto:
        motor.run(ABRIR_PORTA, -FECHAR_SEGURAR_VELOCIDADE)


def corrigir_para_topo():
    erro = erro_topo()
    if erro > TOPO_TOLERANCIA:
        vel = max(SUBIR_VELOCIDADE_MIN, min(SUBIR_VELOCIDADE_MAX, erro * SUBIR_GANHO))
        motor.run(GARRA_PORTA, -vel)
        return False
    motor.stop(GARRA_PORTA, stop=motor.HOLD)
    return True


async def calibrar_topo():
    tempo = 0
    parado = 0
    pos_anterior = motor.relative_position(GARRA_PORTA)
    motor.run(GARRA_PORTA, -CALIBRAR_VELOCIDADE)

    while tempo < CALIBRAR_TIMEOUT_MS:
        if not await esperar(50):
            return
        tempo += 50

        pos = motor.relative_position(GARRA_PORTA)
        if abs(pos - pos_anterior) < CALIBRAR_MOVIMENTO_MIN:
            parado += 50
        else:
            parado = 0
        pos_anterior = pos

        if parado >= CALIBRAR_PARADO_MS and tempo >= 500:
            break

    motor.stop(GARRA_PORTA, stop=motor.HOLD)
    motor.reset_relative_position(GARRA_PORTA, 0)
    print("Topo calibrado | tempo:", tempo, "ms")


async def descer_garra():
    motor.run(GARRA_PORTA, GARRA_VELOCIDADE)
    ok = await esperar(GARRA_TEMPO_MS)
    motor.stop(GARRA_PORTA)
    return ok


async def subir_garra():
    tempo = 0
    while tempo < SUBIR_TIMEOUT_MS and not parou():
        apertar_objeto()
        if corrigir_para_topo():
            return
        await runloop.sleep_ms(50)
        tempo += 50
    if not parou():
        print("AVISO: garra nao chegou ao topo (sem forca? objeto pesado?)")


async def abrir_garra():
    motor.run(ABRIR_PORTA, ABRIR_VELOCIDADE)
    ok = await esperar(ABRIR_TEMPO_MS)
    motor.stop(ABRIR_PORTA)
    return ok


async def fechar_garra():
    motor.run(ABRIR_PORTA, -ABRIR_VELOCIDADE)
    if not await esperar(FECHAR_TEMPO_MS):
        return False
    motor.run(ABRIR_PORTA, -FECHAR_SEGURAR_VELOCIDADE)
    return True


async def pegar_objeto():
    global segurando_objeto

    segurando_objeto = False
    light_matrix.write("V")
    light.color(light.POWER, color.GREEN)

    if not await descer_garra():
        return
    if not await abrir_garra():
        return
    central.send("GARRA_ABERTA")
    print("GARRA_ABERTA enviado")

    if not await esperar_mensagem("FECHAR", ESPERA_HUB1_MS):
        if not parou():
            print("Hub 1 nao mandou FECHAR, cancelando")
            await subir_garra()
        return

    if not await fechar_garra():
        return
    segurando_objeto = True
    await subir_garra()
    if parou():
        return
    central.send("OBJETO")
    print("OBJETO enviado")

    light_matrix.write("-")
    light.color(light.POWER, color.WHITE)


# Um ciclo completo: roda ate apertar o botao direito
async def rodar():
    light_matrix.write("...")
    light.color(light.POWER, color.WHITE)

    # Volta a garra para a abertura inicial (solta objeto de uma rodada anterior)
    motor.run_to_relative_position(ABRIR_PORTA, ABRIR_INICIAL, ABRIR_VELOCIDADE)
    if not await esperar(1000):
        return

    await calibrar_topo()

    while not parou():
        if not central.is_connected:
            light_matrix.write("...")
            print("Procurando Hub 1...")
            central.connect(timeout=2000)
            if central.is_connected:
                light_matrix.write("-")
        else:
            if segurando_objeto:
                apertar_objeto()
                corrigir_para_topo()

            if "SINAL_VERDE" in mensagens:
                mensagens.clear()
                await pegar_objeto()

        await runloop.sleep_ms(50)


async def main():
    global rodando, segurando_objeto

    while True:
        # PARADO: desliga os motores e espera o botao esquerdo
        motor.stop(GARRA_PORTA)
        motor.stop(ABRIR_PORTA)
        light_matrix.write("P")
        light.color(light.POWER, color.RED)

        while not button.pressed(button.LEFT):
            await runloop.sleep_ms(20)
        while button.pressed(button.LEFT):   # espera soltar
            await runloop.sleep_ms(20)

        segurando_objeto = False
        mensagens.clear()
        rodando = True
        print("INICIADO")
        await rodar()
        print("PARADO")


runloop.run(main())