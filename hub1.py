# HUB 1 - Seguidor de linha + pegar objeto + soltar objeto
# Botao ESQUERDO inicia (do zero) | Botao DIREITO para
# Sequencia VERDE: ve verde -> para -> ALINHA nos 2 sensores -> so entao checa objeto -> manda SINAL_VERDE
#   Hub 2 desce e abre a garra -> responde GARRA_ABERTA
#   Hub 1 anda ate o objeto -> manda FECHAR
#   Hub 2 fecha e sobe a garra -> responde OBJETO
#   Hub 1 volta de re por um tempo, gira ate o sensor do lado oposto ver preto e segue a linha ate ver o verde de novo
# Sequencia VERMELHO: ve vermelho carregando o objeto -> para -> ALINHA
#   -> anda um pouco PARA FRENTE -> manda SINAL_VERMELHO
#   Hub 2 desce, solta, sobe e fecha a garra -> responde SOLTOU
#   Hub 1 VOLTA ate os DOIS sensores verem vermelho -> so entao gira ate o sensor
#   do lado oposto ver preto e continua seguindo a linha
#
# Ultrassonico: se ve um obstaculo perto na pista, PARA. Nao interfere na area verde
# (nem enquanto carrega objeto, nem alinhado/procurando verde).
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
motor_force = -220
kp = 2
ki = 0.03
kd = 0.7

# --- Deteccao de verde ---
LIMITE_REFLEXAO_VERDE = 10
CONFIRMACOES_VERDE = 3

# --- Deteccao de vermelho (soltar objeto) ---
LIMITE_REFLEXAO_VERMELHO = 10
CONFIRMACOES_VERMELHO = 3
ESPERA_SOLTAR_MS = 20000

# --- Avancar antes de entregar no vermelho ---
AVANCAR_VERMELHO_MS = 1500       # tempo andando para frente antes de entregar. CALIBRAR!
AVANCAR_VERMELHO_VELOCIDADE = -150   # frente = negativo (igual ao motor_force)

# --- Alinhamento na cor (corrige o robo torto antes do giro) ---
SENSOR_ESQ = port.F             # troque F/E se estiverem invertidos
SENSOR_DIR = port.E
ALINHAR_VELOCIDADE = 120        # devagar, para nao passar do ponto
ALINHAR_TIMEOUT_MS = 4000
ALINHAR_CONFIRMACOES = 2        # leituras seguidas com os 2 na cor
LIMITE_REFLEXAO_ALINHAR = 10
INVERTER_ALINHAMENTO = False    # se girar para o lado errado, troque para True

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
# Tem que ser MENOR que a distancia lida quando o robo esta em cima do verde.
# Veja no terminal "DIST NO VERDE: ..." e coloque um valor abaixo (ex.: 70% dele).
DISTANCIA_PARAR_SEM_VERDE_MM = 60
LEITURAS_PARA_PARAR = 3     # leituras seguidas com objeto para parar (60ms)
ESPERA_VOLTAR_MS = 2000     # tempo sem ver o objeto antes de voltar a andar
LEITURAS_PARA_VOLTAR = ESPERA_VOLTAR_MS // 20   # uma leitura a cada 20ms

# --- Giro de 180 graus guiado por sensor (sem depender de angulo) ---
RE_VELOCIDADE = 150             # velocidade indo de re
RE_TEMPO_MS = 1200              # tempo indo de re. CALIBRAR!
LIMITE_PRETO = 25               # reflexao abaixo disso = preto. CALIBRAR!
SENSOR_FIM_GIRO = port.E        # sensor do lado oposto: o giro para quando ele ve preto
VELOCIDADE_GIRO = 150           # velocidade girando
DIRECAO_GIRO = -1                # 1 gira para um lado, -1 para o outro (no proprio eixo)
GIRO_TIMEOUT_MS = 6000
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
    global parado_objeto, leituras_objeto, leituras_livre
    global contagem_vermelho, alinhado_verde
    alinhado_verde = False
    parado_objeto = False
    leituras_objeto = 0
    leituras_livre = 0
    softlock = False
    erro_anterior = 0
    integral = 0
    verde_enviado = False
    contagem_verde = 0
    contagem_vermelho = 0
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


# Devolve True enquanto o robo deve ficar parado por causa de um objeto sem verde
def bloqueado_por_objeto(dist):
    global parado_objeto, leituras_objeto, leituras_livre

    # Carregando o objeto, na area verde (vendo, alinhado ou voltando): nao para
    if tem_objeto or contagem_verde > 0 or alinhado_verde or procurando_verde:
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


def vermelho_confirmado():
    global contagem_vermelho

    cor = color_sensor.color(port.C)
    reflexao = color_sensor.reflection(port.C)
    if cor == color.RED and reflexao >= LIMITE_REFLEXAO_VERMELHO:
        contagem_vermelho += 1
    else:
        contagem_vermelho = 0
    return contagem_vermelho >= CONFIRMACOES_VERMELHO


def sensor_na_cor(sensor, cor_alvo):
    return (
        color_sensor.color(sensor) == cor_alvo
        and color_sensor.reflection(sensor) >= LIMITE_REFLEXAO_ALINHAR
    )


# Alinha o robo na faixa de cor: so termina quando os DOIS sensores veem a cor.
#  - so o esquerdo ve: esquerda vai pra frente, direita pra tras
#  - so o direito ve: direita vai pra frente, esquerda pra tras
#  - nenhum ve: volta reto ate achar
# Frente = velocidade negativa (igual ao motor_force).
async def alinhar_na_cor(cor_alvo):
    global integral, erro_anterior

    frente = -ALINHAR_VELOCIDADE
    tras = ALINHAR_VELOCIDADE
    if INVERTER_ALINHAMENTO:
        frente, tras = tras, frente

    motor_pair.stop(motor_pair.PAIR_1)
    tempo = 0
    ok = 0

    while tempo < ALINHAR_TIMEOUT_MS and not parou() and not softlock:
        esq = sensor_na_cor(SENSOR_ESQ, cor_alvo)
        dir_ = sensor_na_cor(SENSOR_DIR, cor_alvo)

        if esq and dir_:
            motor_pair.stop(motor_pair.PAIR_1)
            ok += 1
            if ok >= ALINHAR_CONFIRMACOES:
                print("Alinhado!")
                break
        else:
            ok = 0
            if esq and not dir_:
                motor_pair.move_tank(motor_pair.PAIR_1, frente, tras)
            elif dir_ and not esq:
                motor_pair.move_tank(motor_pair.PAIR_1, tras, frente)
            else:
                motor_pair.move_tank(motor_pair.PAIR_1, -frente, -frente)

        await runloop.sleep_ms(20)
        tempo += 20

    if tempo >= ALINHAR_TIMEOUT_MS:
        print("Alinhamento: timeout, seguindo mesmo assim")

    motor_pair.stop(motor_pair.PAIR_1)
    integral = 0
    erro_anterior = 0


# Anda para frente por um tempo fixo (usado antes de entregar no vermelho)
async def avancar_um_pouco():
    tempo = 0
    motor_pair.move(motor_pair.PAIR_1, 0, velocity=AVANCAR_VERMELHO_VELOCIDADE)
    while tempo < AVANCAR_VERMELHO_MS and not parou() and not softlock:
        await runloop.sleep_ms(20)
        tempo += 20
    motor_pair.stop(motor_pair.PAIR_1)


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


async def soltar_objeto():
    motor_pair.stop(motor_pair.PAIR_1)
    mensagens.clear()   # descarta respostas antigas

    bluetooth.send("SINAL_VERMELHO")
    print("SINAL_VERMELHO enviado, aguardando soltar...")
    if not await esperar_mensagem("SOLTOU", ESPERA_SOLTAR_MS):
        print("Hub 2 nao confirmou, continuando mesmo assim")
        return False
    return True


def sensor_no_preto(sensor):
    return color_sensor.reflection(sensor) < LIMITE_PRETO


# Giro de 180 sem angulo:
#  1) (so se com_re=True) anda de re por um tempo fixo
#  2) gira no proprio eixo ate o sensor do lado oposto ver preto
async def girar_ate_preto(com_re=True):
    global integral, erro_anterior

    # 1) RE por tempo (no vermelho nao precisa)
    if com_re:
        tempo = 0
        motor_pair.move(motor_pair.PAIR_1, 0, velocity=RE_VELOCIDADE)  # positivo = tras
        while tempo < RE_TEMPO_MS and not parou() and not softlock:
            await runloop.sleep_ms(20)
            tempo += 20
        motor_pair.stop(motor_pair.PAIR_1)

    # 2) GIRA ate o sensor oposto ver preto
    tempo = 0
    saiu_do_preto = False   # evita parar na hora se ele ja comecar em cima do preto
    # Cada roda em um sentido, mesma velocidade: gira no proprio eixo
    # (frente = velocidade negativa, igual ao motor_force)
    motor_pair.move_tank(
        motor_pair.PAIR_1,
        VELOCIDADE_GIRO * DIRECAO_GIRO,
        -VELOCIDADE_GIRO * DIRECAO_GIRO
    )
    while tempo < GIRO_TIMEOUT_MS and not parou() and not softlock:
        no_preto = sensor_no_preto(SENSOR_FIM_GIRO)
        if not saiu_do_preto:
            if not no_preto:
                saiu_do_preto = True
        elif no_preto:
            break
        await runloop.sleep_ms(10)
        tempo += 10
    motor_pair.stop(motor_pair.PAIR_1)
    if tempo >= GIRO_TIMEOUT_MS:
        print("Giro: nao achou preto (timeout)")

    integral = 0
    erro_anterior = 0


# Um ciclo completo: roda ate apertar o botao direito
async def rodar():
    global verde_enviado, integral, erro_anterior, tem_objeto
    global procurando_verde, ignorar_verde, contagem_verde, contagem_vermelho
    global alinhado_verde

    while not parou():
        sensorA = color_sensor.reflection(port.F)
        sensorB = color_sensor.reflection(port.E)

        dist = distance_sensor.distance(port.D)
        objeto_perto = dist != -1 and dist < DISTANCIA_DETECTAR_MM

        # VERMELHO: alinha, anda pra frente, entrega, volta ate os 2 sensores
        # verem vermelho, so entao gira e continua
        if vermelho_confirmado() and tem_objeto:
            light_matrix.write("R")
            light.color(light.POWER, color.RED)
            print("VERMELHO detectado!")

            if bluetooth.is_connected:
                # 1) alinha na faixa vermelha
                await alinhar_na_cor(color.RED)

                # 2) anda um pouco para frente
                if not parou():
                    await avancar_um_pouco()

                # 3) entrega o objeto (padrao)
                if not parou():
                    await soltar_objeto()
                tem_objeto = False
                procurando_verde = False   # nao precisa mais "procurar o verde"

                # 4) volta ate os DOIS sensores verem vermelho
                if not parou():
                    print("Voltando ate os 2 sensores verem vermelho...")
                    await alinhar_na_cor(color.RED)

                # 5) so agora gira ate o sensor oposto ver preto
                if not parou():
                    await girar_ate_preto(com_re=False)   # so gira, sem ir pra tras

                contagem_vermelho = 0
                integral = 0
                erro_anterior = 0
            else:
                print("Hub 2 nao conectado")

        no_verde = verde_confirmado()

        # VERDE: primeiro ALINHA (assim que ve o verde), so depois checa o objeto
        if no_verde and not alinhado_verde and not procurando_verde and not tem_objeto:
            light_matrix.write("V")
            light.color(light.POWER, color.GREEN)
            print("VERDE detectado, alinhando...")
            await alinhar_na_cor(color.GREEN)
            alinhado_verde = True

            # le o objeto de novo, ja alinhado
            dist = distance_sensor.distance(port.D)
            objeto_perto = dist != -1 and dist < DISTANCIA_DETECTAR_MM
            print("DIST NO VERDE:", dist)   # use para ajustar DISTANCIA_PARAR_SEM_VERDE_MM

        if no_verde or alinhado_verde:
            light_matrix.write("V")
            light.color(light.POWER, color.GREEN)
        else:
            light_matrix.write("-")
            light.color(light.POWER, color.WHITE)

        if procurando_verde:
            # voltando com o objeto: ignora o verde ate passar a faixa de ignorar
            if no_verde and ignorar_verde <= 0:
                procurando_verde = False
                integral = 0
                erro_anterior = 0
                print("Verde encontrado na volta, seguindo a linha")

        elif alinhado_verde and not tem_objeto:
            # alinhado no verde: checa se tem objeto
            if not objeto_perto:
                verde_enviado = False
            elif not verde_enviado:
                verde_enviado = True
                print("ALINHADO + OBJETO detectados!")

                if bluetooth.is_connected:
                    tem_objeto = await pegar_objeto()

                    if tem_objeto and not parou():
                        await girar_ate_preto(com_re=True)
                        procurando_verde = True
                        ignorar_verde = IGNORAR_VERDE_MS
                        contagem_verde = 0

                    alinhado_verde = False
                    integral = 0
                    erro_anterior = 0
                else:
                    print("Hub 2 nao conectado")

        if ignorar_verde > 0:
            ignorar_verde -= 20

        # apertou parar durante a sequencia: nao volta a mover
        if parou():
            break

        # No verde, sem objeto e sem carregar nada: fica parado esperando um objeto
        esperando_objeto = (no_verde or alinhado_verde) and not tem_objeto and not procurando_verde

        if softlock or esperando_objeto or bloqueado_por_objeto(dist):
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