# HUB 1 - Seguidor de linha + pegar objeto
# Sequencia: ve verde + objeto perto -> para -> manda SINAL_VERDE
#   Hub 2 desce e abre a garra -> responde GARRA_ABERTA
#   Hub 1 anda ate o objeto -> manda FECHAR
#   Hub 2 fecha e sobe a garra -> responde OBJETO
#   Hub 1 gira 180 graus e segue a linha de volta ate ver o verde de novo
#   Depois desse verde, continua seguindo a linha normalmente
from hub import port, light_matrix, light
import runloop
import motor_pair
import color_sensor
import color
import distance_sensor

from spikecomm import Peripheral

# =========================
# CONFIGURACAO
# =========================
motor_force = -300
kp = 1.4
ki = 0.01
kd = 1.4

# --- Deteccao de verde ---
LIMITE_REFLEXAO_VERDE = 10   # reflexao minima (0-100) para aceitar o verde
CONFIRMACOES_VERDE = 3       # leituras seguidas de verde (3 x 20ms = 60ms)

# --- Objeto ---
DISTANCIA_DETECTAR_MM = 250     # no verde, so inicia se houver objeto a menos que isso
DISTANCIA_PEGAR_MM = 40         # anda ate ficar a esta distancia do objeto (4 cm)
APROXIMACAO_VELOCIDADE = -200   # velocidade de aproximacao (negativo = frente)
APROXIMACAO_TIMEOUT_MS = 5000   # desiste de se aproximar depois deste tempo
DISTANCIA_PERDIDA_MM = 120      # se o sensor perder o objeto vindo de menos que isso, considera que chegou
LEITURAS_PERDIDA = 5            # leituras seguidas sem medir (-1) para aceitar isso (5 x 20ms)
DEBUG_APROXIMACAO = True        # imprime a distancia durante a aproximacao (para calibrar)
ESPERA_HUB2_MS = 20000          # tempo maximo esperando cada resposta do Hub 2

# --- Giro de 180 graus apos pegar o objeto ---
GRAUS_GIRO_180 = 360            # graus de cada roda para girar 180 (CALIBRAR!)
VELOCIDADE_GIRO = 300           # use -300 para girar para o outro lado
IGNORAR_VERDE_MS = 600          # depois do giro, ignora o verde por este tempo

estado = "Seguidor_De_Linha"
softlock = False
erro_anterior = 0
integral = 0
verde_enviado = False
contagem_verde = 0
tem_objeto = False
procurando_verde = False   # True = voltando com o objeto, esperando ver o verde
ignorar_verde = 0          # ms restantes em que o verde e ignorado

# MOTORES
motor_pair.pair(motor_pair.PAIR_1, port.B, port.A)

# BLUETOOTH
bluetooth = Peripheral("HubA", verbose=True)
bluetooth.advertise()


def receber(msg):
    global softlock

    print("Hub 1 recebeu:", msg)

    if msg == "PARAR":
        softlock = True
    elif msg == "INICIAR":
        softlock = False


bluetooth.listen(receber)


# PID
def pid(sensorA, sensorB):
    global erro_anterior, integral

    erro = sensorA - sensorB
    integral = max(-500, min(500, integral + erro))

    proporcional = erro * kp
    termo_integral = ki * integral
    derivada = kd * (erro - erro_anterior)

    correcao = proporcional + termo_integral + derivada
    erro_anterior = erro

    return correcao


# Uma leitura: cor verde + algo perto do sensor
def leitura_verde():
    cor = color_sensor.color(port.C)
    reflexao = color_sensor.reflection(port.C)
    return cor == color.GREEN and reflexao >= LIMITE_REFLEXAO_VERDE


# VERDE confirmado: varias leituras seguidas
def verde_confirmado():
    global contagem_verde

    if leitura_verde():
        contagem_verde += 1
    else:
        contagem_verde = 0

    return contagem_verde >= CONFIRMACOES_VERDE


# Anda reto ate chegar perto do objeto (devolve True se chegou)
async def ir_ate_objeto():
    tempo = 0
    ultima_valida = None   # ultima leitura valida do sensor
    perdidas = 0           # leituras seguidas sem medir nada (-1)
    chegou = False

    while tempo < APROXIMACAO_TIMEOUT_MS:
        # Parada remota tambem vale durante a aproximacao
        if softlock:
            break

        dist = distance_sensor.distance(port.D)

        if DEBUG_APROXIMACAO and tempo % 200 == 0:
            print("Aproximando | dist:", dist)

        if dist != -1:
            ultima_valida = dist
            perdidas = 0

            if dist <= DISTANCIA_PEGAR_MM:
                chegou = True
                break
        else:
            # Sensor sem leitura: se o objeto sumiu quando ja estava bem perto,
            # ele entrou na "zona cega" do sensor, ou seja, ja chegou
            perdidas += 1
            if (
                ultima_valida is not None
                and ultima_valida <= DISTANCIA_PERDIDA_MM
                and perdidas >= LEITURAS_PERDIDA
            ):
                print("Sensor perdeu o objeto de perto: considerando que chegou")
                chegou = True
                break

        motor_pair.move(motor_pair.PAIR_1, 0, velocity=APROXIMACAO_VELOCIDADE)
        await runloop.sleep_ms(20)
        tempo += 20

    motor_pair.stop(motor_pair.PAIR_1)
    return chegou


# Sequencia completa de pegar o objeto (devolve True se deu tudo certo)
async def pegar_objeto():
    motor_pair.stop(motor_pair.PAIR_1)

    # 1) Pede ao Hub 2 para descer e abrir a garra
    bluetooth.send("SINAL_VERDE")
    print("SINAL_VERDE enviado, aguardando garra abrir...")
    if bluetooth.wait_for("GARRA_ABERTA", timeout=ESPERA_HUB2_MS) is None:
        print("Hub 2 nao abriu a garra, cancelando")
        return False

    # 2) Anda ate o objeto
    if not await ir_ate_objeto():
        print("Nao chegou ao objeto, cancelando")
        return False

    # 3) Pede ao Hub 2 para fechar e subir a garra
    bluetooth.send("FECHAR")
    print("FECHAR enviado, aguardando garra subir...")
    if bluetooth.wait_for("OBJETO", timeout=ESPERA_HUB2_MS) is None:
        print("Hub 2 nao confirmou, continuando mesmo assim")
        return True

    print("Objeto pego!")
    return True


# Gira no proprio eixo (steering 100 = giro no lugar)
async def girar_180():
    motor_pair.stop(motor_pair.PAIR_1)
    await motor_pair.move_for_degrees(
        motor_pair.PAIR_1,
        GRAUS_GIRO_180,
        100,
        velocity=VELOCIDADE_GIRO
    )
    motor_pair.stop(motor_pair.PAIR_1)


# PROGRAMA PRINCIPAL
async def main():
    global softlock, verde_enviado, integral, erro_anterior, tem_objeto
    global procurando_verde, ignorar_verde, contagem_verde

    while True:

        # SENSORES
        sensorA = color_sensor.reflection(port.F)
        sensorB = color_sensor.reflection(port.E)

        dist = distance_sensor.distance(port.D)
        objeto_perto = dist != -1 and dist < DISTANCIA_DETECTAR_MM

        verde = verde_confirmado()

        # VERDE
        if verde:
            light_matrix.write("V")
            light.color(light.POWER, color.GREEN)

            if procurando_verde:
                # Voltando com o objeto: achou o verde, segue a linha depois dele
                if ignorar_verde <= 0:
                    procurando_verde = False
                    integral = 0
                    erro_anterior = 0
                    print("Verde encontrado na volta, seguindo a linha")

            # Inicia a sequencia so se houver objeto perto e a garra estiver vazia
            elif objeto_perto and not verde_enviado and not tem_objeto:
                verde_enviado = True
                print("VERDE + OBJETO detectados!")

                if bluetooth.is_connected:
                    tem_objeto = await pegar_objeto()

                    if tem_objeto:
                        await girar_180()
                        procurando_verde = True
                        ignorar_verde = IGNORAR_VERDE_MS
                        contagem_verde = 0

                    # Zera o PID e volta a seguir a linha
                    integral = 0
                    erro_anterior = 0
                else:
                    print("Hub 2 nao conectado")
        else:
            verde_enviado = False
            light_matrix.write("-")
            light.color(light.POWER, color.WHITE)

        if ignorar_verde > 0:
            ignorar_verde -= 20

        # PARADA REMOTA
        if softlock:
            motor_pair.stop(motor_pair.PAIR_1)
            await runloop.sleep_ms(20)
            continue

        # SEGUIDOR DE LINHA
        if estado == "Seguidor_De_Linha":
            correcao = pid(sensorA, sensorB)
            correcao = max(-100, min(100, correcao))

            motor_pair.move(
                motor_pair.PAIR_1,
                int(round(correcao)),
                velocity=motor_force
            )

        await runloop.sleep_ms(20)


runloop.run(main())