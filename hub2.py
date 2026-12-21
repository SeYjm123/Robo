# HUB 2 - Garra
# Ao ligar: sobe a garra ate o batente (sem peso) e SALVA essa posicao como TOPO (0).
# SINAL_VERDE -> desce a garra, abre (motor A) e responde GARRA_ABERTA
# FECHAR      -> fecha a garra, sobe ate a posicao TOPO e responde OBJETO
# Enquanto segura o objeto, um laco corrige a altura o tempo todo para ficar no TOPO.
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
GARRA_TEMPO_MS = 1000             # tempo DESCENDO, em milissegundos

# Calibracao inicial (sobe ate o batente, sem peso)
CALIBRAR_VELOCIDADE = 300         # graus/s subindo ate travar
CALIBRAR_TIMEOUT_MS = 5000        # tempo maximo da calibracao
CALIBRAR_PARADO_MS = 400          # tempo sem se mexer para considerar que chegou no batente
CALIBRAR_MOVIMENTO_MIN = 3        # graus por leitura abaixo disso = "parado"

# Subida e manutencao no topo (controle por posicao)
TOPO = 0                          # posicao salva do topo (definida na calibracao)
TOPO_TOLERANCIA = 8               # graus: dentro disso do topo = chegou
SUBIR_VELOCIDADE_MAX = 500        # graus/s maxima subindo
SUBIR_VELOCIDADE_MIN = 80         # graus/s minima (para nao travar perto do topo)
SUBIR_GANHO = 5                   # velocidade = erro * ganho (limitada entre min e max)
SUBIR_ACELERACAO = 5000           # graus/s2. Alto de proposito: como motor.run e reenviado a cada
                                  # 50 ms com velocidade diferente, a rampa padrao (1000) reinicia
                                  # toda vez e a garra so anda ~1 grau por vez
SUBIR_TIMEOUT_MS = 4000           # tempo maximo subindo ate o topo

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


# Posicao atual da garra em relacao ao topo (positivo = abaixo do topo)
def erro_topo():
    return motor.relative_position(GARRA_PORTA) - TOPO


# Mantem o aperto no objeto
def apertar_objeto():
    if segurando_objeto:
        motor.run(ABRIR_PORTA, -FECHAR_SEGURAR_VELOCIDADE)


# Uma correcao de altura: se estiver abaixo do topo, empurra para cima;
# se ja estiver no topo, segura (HOLD). Chamada a cada loop.
def corrigir_para_topo():
    erro = erro_topo()

    if erro > TOPO_TOLERANCIA:
        vel = erro * SUBIR_GANHO
        vel = max(SUBIR_VELOCIDADE_MIN, min(SUBIR_VELOCIDADE_MAX, vel))
        motor.run(GARRA_PORTA, -vel, acceleration=SUBIR_ACELERACAO)
        return False

    motor.stop(GARRA_PORTA, stop=motor.HOLD)
    return True


async def calibrar_topo():
    # Sobe ate TRAVAR no batente (so no inicio, sem peso) e salva essa posicao como topo
    global TOPO

    tempo = 0
    parado = 0
    pos_anterior = motor.relative_position(GARRA_PORTA)

    motor.run(GARRA_PORTA, -CALIBRAR_VELOCIDADE)

    while tempo < CALIBRAR_TIMEOUT_MS:
        await runloop.sleep_ms(50)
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
    TOPO = 0
    print("Topo calibrado em", TOPO, "| tempo:", tempo, "ms")


async def descer_garra():
    motor.run(GARRA_PORTA, GARRA_VELOCIDADE)
    await runloop.sleep_ms(GARRA_TEMPO_MS)
    motor.stop(GARRA_PORTA)
    print("Garra desceu | pos:", motor.relative_position(GARRA_PORTA))


async def subir_garra():
    # Sobe ate a posicao TOPO salva (nao ate "parar de se mexer")
    tempo = 0
    chegou = False

    while tempo < SUBIR_TIMEOUT_MS:
        apertar_objeto()
        if corrigir_para_topo():
            chegou = True
            break
        await runloop.sleep_ms(50)
        tempo += 50

    print(
        "Garra subiu | pos:", motor.relative_position(GARRA_PORTA),
        "| topo:", TOPO,
        "| chegou:", chegou,
        "| tempo:", tempo, "ms"
    )
    if not chegou:
        print("AVISO: garra nao chegou ao topo (sem forca? objeto pesado?)")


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

    # 3) Fecha, sobe ate o topo salvo e avisa que acabou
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

    # Sobe ate o batente e salva essa posicao como topo
    await calibrar_topo()

    # Tenta conectar ate conseguir (Hub 1 precisa estar ligado e anunciando)
    while not central.is_connected:
        print("Procurando Hub 1...")
        central.connect()
        await runloop.sleep_ms(500)

    print("Hub 1 conectado!")
    light_matrix.write("-")

    while True:
        # Segurando o objeto: aperta a garra e mantem a altura no topo salvo
        if segurando_objeto:
            apertar_objeto()
            corrigir_para_topo()

        if sinal_recebido:
            sinal_recebido = False
            await pegar_objeto()

        # Se a conexao cair, reconecta
        if not central.is_connected:
            light_matrix.write("...")
            central.connect()

        await runloop.sleep_ms(50)


runloop.run(main())