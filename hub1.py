# HUB 1 - Seguidor de linha (3 sensores) + pegar objeto
# Botao ESQUERDO inicia (do zero) | Botao DIREITO para
# Sensores: F (esquerda) e E (direita) = PID | C (meio) = anti-oscilacao + velocidade + verde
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

# PID dos sensores laterais (F e E)
kp = 0.9
ki = 0.01
kd = 0.4

# Sensor do meio (C)
ALVO_MEIO = 20          # CALIBRAR! reflexao do sensor C centralizado na linha preta
ZONA_MORTA_MEIO = 8     # diferenca ate aqui e ignorada
RANGE_MEIO = 40         # quanto acima da zona morta = totalmente fora da linha
FATOR_VEL_MIN = 0.9     # velocidade minima = 90% de motor_force (1.0 = nao reduz)
DEBUG_MEIO = False      # True = imprime meio, oscilacao e ganho

# --- Anti-oscilacao (usa o erro lateral + o meio) ---
# O robo conta quantas vezes o erro lateral troca de sinal (= oscilando).
# Se esta oscilando E o meio diz que esta em cima da linha, suaviza a correcao.
# Se o meio saiu da linha (curva), mantem a correcao total.
ZONA_ERRO = 3           # |F - E| menor que isso nao conta como troca de lado
DECAIMENTO_OSC = 0.97   # o contador de oscilacao diminui a cada ciclo (20ms)
OSC_MAX = 3.0           # contador a partir do qual a suavizacao e maxima
REDUCAO_KP_MAX = 0.6    # no maximo tira 60% do kp (ganho minimo = 40%)
KD_EXTRA = 1.5          # no maximo soma 150% ao kd (mais amortecimento)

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

# --- Objeto na frente SEM verde: para e espera ---
# Tem que ser MENOR que a distancia lida quando o robo esta em cima do verde
DISTANCIA_PARAR_SEM_VERDE_MM = 40
LEITURAS_PARA_PARAR = 3     # leituras seguidas com objeto para parar (60ms)
LEITURAS_PARA_VOLTAR = 10   # leituras seguidas sem objeto para voltar (200ms)

# --- Giro de 180 graus ---
GRAUS_GIRO_180 = 520            # CALIBRAR!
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


def zerar_pid():
    global erro_anterior, integral, oscilacao, sinal_erro
    erro_anterior = 0
    integral = 0
    oscilacao = 0.0
    sinal_erro = 0


# Volta todas as variaveis ao estado de quando o programa comecou
def resetar():
    global softlock, verde_enviado, contagem_verde
    global tem_objeto, procurando_verde, ignorar_verde
    global parado_objeto, leituras_objeto, leituras_livre
    parado_objeto = False
    leituras_objeto = 0
    leituras_livre = 0
    softlock = False
    verde_enviado = False
    contagem_verde = 0
    tem_objeto = False
    procurando_verde = False
    ignorar_verde = 0
    zerar_pid()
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


# Devolve True enquanto o robo deve ficar parado por causa de um objeto sem verde
def bloqueado_por_objeto(dist):
    global parado_objeto, leituras_objeto, leituras_livre

    # Carregando o objeto, ou vendo verde (mesmo antes de confirmar): nao para
    if tem_objeto or contagem_verde > 0:
        parado_objeto = False
        leituras_objeto = 0
        return False

    if dist != -1 and dist < DISTANCIA_PARAR_SEM_VERDE_MM:
        leituras_objeto += 1
        leituras_livre = 0
        if leituras_objeto >= LEITURAS_PARA_PARAR:
            parado_objeto = True
    else:
        leituras_livre += 1
        leituras_objeto = 0
        if leituras_livre >= LEITURAS_PARA_VOLTAR:
            parado_objeto = False

    return parado_objeto


# Quanto o sensor do meio esta em cima da linha: 1 = centrado, 0 = fora
def centrado_meio(sensorM):
    erro_m = max(0, sensorM - ALVO_MEIO - ZONA_MORTA_MEIO)
    return 1 - min(erro_m, RANGE_MEIO) / RANGE_MEIO


# PID lateral com anti-oscilacao:
#  1) conta as trocas de lado do erro (oscilacao)
#  2) se esta oscilando e o meio esta na linha: diminui o kp e aumenta o kd
#  3) se o meio saiu da linha (curva): ganho total, sem suavizar
def pid(sensorA, sensorB, sensorM, usar_meio):
    global erro_anterior, integral, oscilacao, sinal_erro

    erro = sensorA - sensorB

    # --- mede a oscilacao ---
    oscilacao *= DECAIMENTO_OSC
    if erro > ZONA_ERRO:
        novo = 1
    elif erro < -ZONA_ERRO:
        novo = -1
    else:
        novo = 0
    if novo != 0:
        if sinal_erro != 0 and novo != sinal_erro:
            oscilacao += 1
        sinal_erro = novo

    # --- decide o quanto suavizar ---
    if usar_meio:
        osc_norm = min(oscilacao, OSC_MAX) / OSC_MAX
        centrado = centrado_meio(sensorM)
        suavizar = osc_norm * centrado
    else:
        suavizar = 0

    kp_ef = kp * (1 - REDUCAO_KP_MAX * suavizar)
    kd_ef = kd * (1 + KD_EXTRA * suavizar)

    if DEBUG_MEIO:
        print("M:", sensorM, "| osc:", round(oscilacao, 1), "| suavizar:", round(suavizar, 2))

    integral = max(-500, min(500, integral + erro))
    correcao = erro * kp_ef + ki * integral + kd_ef * (erro - erro_anterior)
    erro_anterior = erro
    return correcao


# Velocidade menor quando o sensor do meio sai da linha
def velocidade_meio(sensorM, usar_meio):
    if not usar_meio:
        return motor_force
    reducao = 1 - centrado_meio(sensorM)
    return int(motor_force * (1 - reducao * (1 - FATOR_VEL_MIN)))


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
    motor_pair.move(motor_pair.PAIR_1, -100, velocity=VELOCIDADE_GIRO)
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
    global verde_enviado, tem_objeto
    global procurando_verde, ignorar_verde, contagem_verde

    while not parou():
        sensorA = color_sensor.reflection(port.F)
        sensorB = color_sensor.reflection(port.E)
        sensorM = color_sensor.reflection(port.C)

        dist = distance_sensor.distance(port.D)
        objeto_perto = dist != -1 and dist < DISTANCIA_DETECTAR_MM

        if verde_confirmado():
            light_matrix.write("V")
            light.color(light.POWER, color.GREEN)

            if procurando_verde:
                if ignorar_verde <= 0:
                    procurando_verde = False
                    zerar_pid()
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

                    zerar_pid()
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

        if softlock or bloqueado_por_objeto(dist):
            motor_pair.stop(motor_pair.PAIR_1)
        else:
            # o meio so atua quando nao ha sinal de verde
            usar_meio = contagem_verde == 0
            correcao = max(-100, min(100, pid(sensorA, sensorB, sensorM, usar_meio)))
            motor_pair.move(
                motor_pair.PAIR_1,
                int(round(correcao)),
                velocity=velocidade_meio(sensorM, usar_meio)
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