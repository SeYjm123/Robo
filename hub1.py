# HUB 1 - Seguidor de linha + pegar objeto
# Botao ESQUERDO inicia (do zero) | Botao DIREITO para
# Sequencia: ve verde + objeto perto -> para -> manda SINAL_VERDE
#   Hub 2 desce e abre a garra -> responde GARRA_ABERTA
#   Hub 1 anda ate o objeto -> manda FECHAR
#   Hub 2 fecha e sobe a garra -> responde OBJETO
#   Hub 1 gira 180 graus e segue a linha de volta ate ver o verde de novo
from hub import port, light_matrix, light, button
import runloop
import motor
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
LIMITE_REFLEXAO_VERDE = 10
CONFIRMACOES_VERDE = 3

# --- Objeto ---
DISTANCIA_DETECTAR_MM = 250
DISTANCIA_PEGAR_MM = 40
APROXIMACAO_VELOCIDADE = -200
APROXIMACAO_TIMEOUT_MS = 5000
DISTANCIA_PERDIDA_MM = 120
LEITURAS_PERDIDA = 5
DEBUG_APROXIMACAO = True
ESPERA_HUB2_MS = 20000

# --- Giro de 180 graus ---
GRAUS_GIRO_180 = 360            # CALIBRAR!
VELOCIDADE_GIRO = 300
GIRO_TIMEOUT_MS = 5000
IGNORAR_VERDE_MS = 600

rodando = False
mensagens = []   # mensagens recebidas do Hub 2

# MOTORES
motor_pair.pair(motor_pair.PAIR_1, port.B, port.A)

# BLUETOOTH (ligado uma vez so, continua ativo mesmo com o robo parado)
bluetooth = Peripheral("HubA", verbose=True)


def receber(msg):
    global softlock
    print("Hub 1 recebeu:", msg)
    if msg == "PARAR":
        softlock = True
    elif msg == "INICIAR":
        softlock = False
    else:
        mensagens.append(msg)


bluetooth.listen(receber)
bluetooth.advertise()


# Volta todas as variaveis ao estado de quando o programa comecou
def resetar():
    global softlock, erro_anterior, integral, verde_enviado, contagem_verde
    global tem_objeto, procurando_verde, ignorar_verde
    softlock = False
    erro_anterior = 0
    integral = 0
    verde_enviado = False
    contagem_verde = 0
    tem_objeto = False
    procurando_verde = False
    ignorar_verde = 0
    mensagens.clear()


resetar()


# True se o botao direito foi apertado
def parou():
    global rodando
    if button.pressed(button.RIGHT):
        rodando = False
    return not rodando


# Espera uma mensagem do Hub 2 sem travar o botao direito
async def esperar_mensagem(esperada, timeout):
    tempo = 0
    while tempo < timeout and not parou():
        if esperada in mensagens:
            mensagens.remove(esperada)
            return True
        await runloop.sleep_ms(20)
        tempo += 20
    return False


def pid(sensorA, sensorB):
    global erro_anterior, integral

    erro = sensorA - sensorB
    integral = max(-500, min(500, integral + erro))
    correcao = erro * kp + ki * integral + kd * (erro - erro_anterior)
    erro_anterior = erro
    return correcao


def verde_confirmado():
    global contagem_verde

    cor = color_sensor.color(port.C)
    reflexao = color_sensor.reflection(port.C)
    if cor == color.GREEN and reflexao >= LIMITE_REFLEXAO_VERDE:
        contagem_verde += 1
    else:
        contagem_verde = 0
    return contagem_verde >= CONFIRMACOES_VERDE


async def ir_ate_objeto():
    tempo = 0
    ultima_valida = None
    perdidas = 0
    chegou = False

    while tempo < APROXIMACAO_TIMEOUT_MS:
        if softlock or parou():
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


async def pegar_objeto():
    motor_pair.stop(motor_pair.PAIR_1)
    mensagens.clear()   # descarta respostas antigas

    bluetooth.send("SINAL_VERDE")
    print("SINAL_VERDE enviado, aguardando garra abrir...")
    if not await esperar_mensagem("GARRA_ABERTA", ESPERA_HUB2_MS):
        print("Garra nao abriu, cancelando")
        return False

    if not await ir_ate_objeto():
        print("Nao chegou ao objeto, cancelando")
        return False

    bluetooth.send("FECHAR")
    print("FECHAR enviado, aguardando garra subir...")
    if not await esperar_mensagem("OBJETO", ESPERA_HUB2_MS):
        print("Hub 2 nao confirmou, continuando mesmo assim")
    return True


# Gira no proprio eixo, podendo ser interrompido
async def girar_180():
    inicio = motor.relative_position(port.B)
    tempo = 0
    motor_pair.move(motor_pair.PAIR_1, 100, velocity=VELOCIDADE_GIRO)
    while (
        abs(motor.relative_position(port.B) - inicio) < GRAUS_GIRO_180
        and tempo < GIRO_TIMEOUT_MS
        and not parou()
    ):
        await runloop.sleep_ms(10)
        tempo += 10
    motor_pair.stop(motor_pair.PAIR_1)


# Um ciclo completo: roda ate apertar o botao direito
async def rodar():
    global verde_enviado, integral, erro_anterior, tem_objeto
    global procurando_verde, ignorar_verde, contagem_verde

    while not parou():
        sensorA = color_sensor.reflection(port.F)
        sensorB = color_sensor.reflection(port.E)

        dist = distance_sensor.distance(port.D)
        objeto_perto = dist != -1 and dist < DISTANCIA_DETECTAR_MM

        if verde_confirmado():
            light_matrix.write("V")
            light.color(light.POWER, color.GREEN)

            if procurando_verde:
                if ignorar_verde <= 0:
                    procurando_verde = False
                    integral = 0
                    erro_anterior = 0
                    print("Verde encontrado na volta, seguindo a linha")

            elif objeto_perto and not verde_enviado and not tem_objeto:
                verde_enviado = True
                print("VERDE + OBJETO detectados!")

                if bluetooth.is_connected:
                    tem_objeto = await pegar_objeto()

                    if tem_objeto and not parou():
                        await girar_180()
                        procurando_verde = True
                        ignorar_verde = IGNORAR_VERDE_MS
                        contagem_verde = 0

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

        # apertou parar durante a sequencia: nao volta a mover
        if parou():
            break

        if softlock:
            motor_pair.stop(motor_pair.PAIR_1)
        else:
            correcao = max(-100, min(100, pid(sensorA, sensorB)))
            motor_pair.move(
                motor_pair.PAIR_1,
                int(round(correcao)),
                velocity=motor_force
            )

        await runloop.sleep_ms(20)


async def main():
    global rodando

    while True:
        # PARADO: espera o botao esquerdo
        motor_pair.stop(motor_pair.PAIR_1)
        light_matrix.write("P")
        light.color(light.POWER, color.RED)

        while not button.pressed(button.LEFT):
            await runloop.sleep_ms(20)
        while button.pressed(button.LEFT):   # espera soltar
            await runloop.sleep_ms(20)

        resetar()
        rodando = True
        print("INICIADO")
        await rodar()
        print("PARADO")


runloop.run(main())