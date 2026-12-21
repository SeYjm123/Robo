# HUB 2 - Garra
# Botao ESQUERDO inicia (do zero) | Botao DIREITO para
# Ao iniciar: sobe a garra ate o batente (sem peso) e SALVA essa posicao como TOPO (0).
# SINAL_VERDE    -> ABRE a garra (motor A), depois DESCE, e responde GARRA_ABERTA
# FECHAR         -> fecha a garra, sobe ate a posicao TOPO e responde OBJETO
# SINAL_VERMELHO -> desce, solta (abre), sobe, fecha e responde SOLTOU
# Segurando o objeto: aperta ate o motor A parar de se mexer, SALVA esse angulo e
#   TRAVA o motor nele (HOLD). Ele so destrava quando for entregar o objeto (SINAL_VERMELHO).
#   Se a garra abrir um pouco mesmo travada, aperta de novo e trava no novo angulo.
from hub import port, light_matrix, light, button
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
CALIBRAR_VELOCIDADE = 150         # graus/s subindo ate travar
CALIBRAR_TIMEOUT_MS = 5000        # tempo maximo da calibracao
CALIBRAR_PARADO_MS = 400          # tempo sem se mexer para considerar que chegou no batente
CALIBRAR_MOVIMENTO_MIN = 3        # graus por leitura abaixo disso = "parado"

# Subida e manutencao no topo (controle por posicao)
TOPO = 0                          # posicao salva do topo (definida na calibracao)
TOPO_TOLERANCIA = 8               # graus: dentro disso do topo = chegou
SUBIR_VELOCIDADE_MAX = 400        # graus/s maxima subindo
SUBIR_VELOCIDADE_MIN = 80         # graus/s minima (para nao travar perto do topo)
SUBIR_GANHO = 12                   # velocidade = erro * ganho (limitada entre min e max)
SUBIR_ACELERACAO = 500           # graus/s2. Alto de proposito: como motor.run e reenviado a cada
                                  # 50 ms com velocidade diferente, a rampa padrao (1000) reinicia
                                  # toda vez e a garra so anda ~1 grau por vez
SUBIR_TIMEOUT_MS = 4000           # tempo maximo subindo ate o topo

# Motor que abre/fecha a garra
ABRIR_PORTA = port.A
ABRIR_VELOCIDADE = 300            # graus/s. Positivo = abrir; use -150 para inverter
ABRIR_TEMPO_MS = 300              # tempo abrindo
FECHAR_TEMPO_MS = 500             # tempo fechando
FECHAR_SEGURAR_VELOCIDADE = 30    # forca constante apertando o objeto

# Vigia da garra (depois de pegar o objeto)
APERTO_JANELA_MS = 300            # janela de tempo para decidir se o motor parou
APERTO_MOVIMENTO_MIN = 2          # graus: andou menos que isso na janela = parado -> trava
ABERTURA_TOLERANCIA = 8           # graus: abriu mais que isso desde que travou -> aperta de novo

ESPERA_HUB1_MS = 30000            # tempo maximo esperando o Hub 1 mandar FECHAR

rodando = False
segurando_objeto = False
sinal_recebido = False
sinal_vermelho = False
mensagens = []   # mensagens recebidas do Hub 1 (alem do SINAL_VERDE e SINAL_VERMELHO)

# Estado do vigia da garra
aperto_ativo = False    # True = motor A esta forcando para fechar (antes de travar)
pos_fechada = 0         # angulo SALVO do motor A quando a garra parou de fechar (onde ele trava)
pos_janela = 0          # posicao no comeco da janela atual
tempo_janela = 0        # ms acumulados na janela atual

# BLUETOOTH (ligado uma vez so, continua ativo mesmo com a garra parada)
central = Central("HubA", verbose=True)


def receber(msg):
    global sinal_recebido, sinal_vermelho
    print("Hub 2 recebeu:", msg)
    if msg == "SINAL_VERDE":
        sinal_recebido = True
    elif msg == "SINAL_VERMELHO":
        sinal_vermelho = True
    else:
        mensagens.append(msg)


central.listen(receber)


# Volta todas as variaveis ao estado de quando o programa comecou
def resetar():
    global segurando_objeto, sinal_recebido, sinal_vermelho
    global aperto_ativo, pos_fechada, pos_janela, tempo_janela
    segurando_objeto = False
    sinal_recebido = False
    sinal_vermelho = False
    aperto_ativo = False
    pos_fechada = 0
    pos_janela = 0
    tempo_janela = 0
    mensagens.clear()


resetar()


# True se o botao direito foi apertado
def parou():
    global rodando
    if button.pressed(button.RIGHT):
        rodando = False
    return not rodando


# Dorme em pedacinhos, podendo ser interrompido. Devolve False se parou.
async def esperar_ms(ms):
    tempo = 0
    while tempo < ms:
        if parou():
            return False
        await runloop.sleep_ms(10)
        tempo += 10
    return not parou()


# Espera uma mensagem do Hub 1 sem travar o botao direito
async def esperar_mensagem(esperada, timeout):
    tempo = 0
    while tempo < timeout and not parou():
        if esperada in mensagens:
            mensagens.remove(esperada)
            return True
        await runloop.sleep_ms(20)
        tempo += 20
    return False


# Solta os motores (usado ao parar)
def soltar_motores():
    motor.stop(GARRA_PORTA)
    motor.stop(ABRIR_PORTA)


# Posicao atual da garra em relacao ao topo (positivo = abaixo do topo)
def erro_topo():
    return motor.relative_position(GARRA_PORTA) - TOPO


# Comeca a apertar o objeto e reinicia a janela de observacao
def iniciar_aperto():
    global aperto_ativo, pos_janela, tempo_janela
    aperto_ativo = True
    pos_janela = motor.relative_position(ABRIR_PORTA)
    tempo_janela = 0
    motor.run(ABRIR_PORTA, -FECHAR_SEGURAR_VELOCIDADE)


# Vigia da garra. Chamada a cada 50 ms enquanto segura o objeto.
#  - apertando: forca devagar ate o motor A ficar parado na janela, ai SALVA o angulo
#    e TRAVA o motor nele (HOLD)
#  - travado: so observa; se abrir mais que a tolerancia, aperta de novo e trava de novo
def apertar_objeto():
    global aperto_ativo, pos_fechada, pos_janela, tempo_janela

    if not segurando_objeto:
        return

    pos = motor.relative_position(ABRIR_PORTA)

    if aperto_ativo:
        motor.run(ABRIR_PORTA, -FECHAR_SEGURAR_VELOCIDADE)
        tempo_janela += 50
        if tempo_janela >= APERTO_JANELA_MS:
            if abs(pos - pos_janela) < APERTO_MOVIMENTO_MIN:
                # parou: salva o angulo e TRAVA o motor nele
                aperto_ativo = False
                pos_fechada = pos
                motor.stop(ABRIR_PORTA, stop=motor.HOLD)
                print("Garra travada (HOLD) no angulo", pos)
            else:
                pos_janela = pos
                tempo_janela = 0
    else:
        # ja esta travado em pos_fechada; so confere se nao abriu
        if abs(pos - pos_fechada) > ABERTURA_TOLERANCIA:
            print("Garra abriu (", pos_fechada, "->", pos, ") | apertando de novo")
            iniciar_aperto()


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

    while tempo < CALIBRAR_TIMEOUT_MS and not parou():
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

    if parou():
        soltar_motores()
        return

    motor.stop(GARRA_PORTA, stop=motor.HOLD)
    motor.reset_relative_position(GARRA_PORTA, 0)
    TOPO = 0
    print("Topo calibrado em", TOPO, "| tempo:", tempo, "ms")


async def descer_garra():
    motor.run(GARRA_PORTA, GARRA_VELOCIDADE)
    await esperar_ms(GARRA_TEMPO_MS)
    motor.stop(GARRA_PORTA)
    print("Garra desceu | pos:", motor.relative_position(GARRA_PORTA))


async def subir_garra():
    # Sobe ate a posicao TOPO salva (nao ate "parar de se mexer")
    tempo = 0
    chegou = False

    while tempo < SUBIR_TIMEOUT_MS and not parou():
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
    if not chegou and not parou():
        print("AVISO: garra nao chegou ao topo (sem forca? objeto pesado?)")


async def abrir_garra():
    # motor.run ja destrava o HOLD do motor A e abre
    motor.run(ABRIR_PORTA, ABRIR_VELOCIDADE)
    await esperar_ms(ABRIR_TEMPO_MS)
    motor.stop(ABRIR_PORTA)


async def fechar_garra():
    motor.run(ABRIR_PORTA, -ABRIR_VELOCIDADE)
    await esperar_ms(FECHAR_TEMPO_MS)
    if parou():
        return
    # continua apertando devagar; o vigia decide quando salvar o angulo e travar
    iniciar_aperto()


# Fecha a garra vazia (sem ativar o vigia de aperto)
async def fechar_garra_vazia():
    motor.run(ABRIR_PORTA, -ABRIR_VELOCIDADE)
    await esperar_ms(FECHAR_TEMPO_MS)
    motor.stop(ABRIR_PORTA)


async def pegar_objeto():
    global segurando_objeto

    segurando_objeto = False
    mensagens.clear()   # descarta respostas antigas
    light_matrix.write("V")
    light.color(light.POWER, color.GREEN)

    # 1) ABRE a garra primeiro e so depois DESCE
    await abrir_garra()
    if parou():
        return
    await descer_garra()
    if parou():
        return
    central.send("GARRA_ABERTA")
    print("GARRA_ABERTA enviado")

    # 2) Espera o Hub 1 chegar no objeto
    if not await esperar_mensagem("FECHAR", ESPERA_HUB1_MS):
        if parou():
            return
        print("Hub 1 nao mandou FECHAR, cancelando")
        await subir_garra()
        return

    # 3) Fecha, trava no angulo, sobe ate o topo salvo e avisa que acabou
    await fechar_garra()
    if parou():
        return
    segurando_objeto = True
    await subir_garra()
    if parou():
        return
    central.send("OBJETO")
    print("OBJETO enviado")

    light_matrix.write("-")
    light.color(light.POWER, color.WHITE)


async def soltar_objeto():
    global segurando_objeto, aperto_ativo

    # Desliga o vigia e DESTRAVA o motor A (so aqui, na entrega)
    segurando_objeto = False
    aperto_ativo = False
    motor.stop(ABRIR_PORTA)
    print("Garra destravada para entregar")
    light_matrix.write("R")
    light.color(light.POWER, color.RED)

    # 1) Desce
    await descer_garra()
    if parou():
        return

    # 2) Solta (abre)
    await abrir_garra()
    if parou():
        return

    # 3) Levanta ate o topo salvo
    await subir_garra()
    if parou():
        return

    # 4) Fecha
    await fechar_garra_vazia()
    if parou():
        return

    central.send("SOLTOU")
    print("SOLTOU enviado")

    light_matrix.write("-")
    light.color(light.POWER, color.WHITE)


# Um ciclo completo: roda ate apertar o botao direito
async def rodar():
    global sinal_recebido, sinal_vermelho

    light_matrix.write("...")
    light.color(light.POWER, color.YELLOW)

    # Sobe ate o batente e salva essa posicao como topo
    await calibrar_topo()
    if parou():
        return

    # Tenta conectar ate conseguir (Hub 1 precisa estar ligado e anunciando)
    while not central.is_connected and not parou():
        print("Procurando Hub 1...")
        central.connect()
        await runloop.sleep_ms(500)

    if parou():
        return

    print("Hub 1 conectado!")
    light_matrix.write("-")
    light.color(light.POWER, color.WHITE)

    while not parou():
        # Segurando o objeto: vigia a garra e mantem a altura no topo salvo
        if segurando_objeto:
            apertar_objeto()
            corrigir_para_topo()

        if sinal_recebido:
            sinal_recebido = False
            await pegar_objeto()
            if parou():
                break

        if sinal_vermelho:
            sinal_vermelho = False
            await soltar_objeto()
            if parou():
                break

        # Se a conexao cair, reconecta
        if not central.is_connected:
            light_matrix.write("...")
            central.connect()

        await runloop.sleep_ms(50)


async def main():
    global rodando

    while True:
        # PARADO: solta os motores e espera o botao esquerdo
        soltar_motores()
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
        soltar_motores()
        print("PARADO")


runloop.run(main())