
from spikecomm import Central
import time

central = Central("HubA", verbose=True)

print("Procurando Hub 1...")

central.connect()

print("Hub 1 conectado!")

def receber(msg):
    print("Mensagem recebida:", msg)

    if msg == "SINAL_VERDE":
        print("VERDE DETECTADO!")
        executar_acao()

def executar_acao():
    print("EXECUTANDO ACAO DO HUB 2!")

central.listen(receber)

while True:
    time.sleep_ms(100)
